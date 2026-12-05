"""The network, in a form that is exactly integer arithmetic once quantized.

Input: frames of 16 band levels (unsigned 8-bit), 50 a second.  A stack of 1-D
convolutions over time with ReLU, then one linear layer that gives 9 class
scores for every output column; a clip's scores are the sum over its columns.

Integer form (what `infer_int` computes and the chip will):

    acc = sum(w * a) + b          w signed 8-bit, a unsigned 8-bit, b signed 16-bit
    a'  = min(255, max(0, acc >> 6))          (hidden layers)
    score = acc                               (last layer)

During training the same thing is computed in floating point on values that
are exact multiples of the integer steps (a/32, w/64, b/2048), with rounding
passed straight through for the gradient, so the trained network and the
integer one give the same numbers.
"""
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

A_STEP = 32.0       # activation: integer / 32
W_STEP = 64.0       # weight: integer / 64
B_STEP = A_STEP * W_STEP
SHIFT = 6           # acc >> 6 gives the next activation

ARCHS = {
    # (channels out, kernel, stride, dilation) per hidden layer
    "strided":  [(24, 3, 1, 1), (32, 3, 2, 1), (32, 3, 2, 1), (48, 3, 2, 1)],
    "strided10": [(24, 3, 2, 1), (24, 3, 1, 1), (32, 3, 2, 1), (32, 3, 2, 1), (48, 3, 2, 1)],
    "strided-s": [(16, 3, 1, 1), (24, 3, 2, 1), (24, 3, 2, 1), (32, 3, 2, 1)],
    "dilated":  [(24, 3, 1, 1), (24, 3, 1, 2), (24, 3, 1, 4), (24, 3, 1, 8)],
    "dilated5": [(32, 3, 1, 1), (32, 3, 1, 2), (32, 3, 1, 4), (32, 3, 1, 8), (32, 3, 1, 1)],
    # 64 channels, 880 bytes of column history: the one the RTL is sized for
    "s64":      [(64, 3, 1, 1), (64, 3, 2, 1), (64, 3, 1, 1), (64, 3, 2, 1), (64, 3, 2, 1)],
    "wide":     [(48, 3, 1, 1), (64, 3, 2, 1), (64, 3, 2, 1), (96, 3, 2, 1)],
}


class FloatNet(nn.Module):
    """The same network with batch normalization, for the first, floating
    point part of training.  `fold_into` moves it into a Net: each
    normalization becomes part of the convolution before it."""
    def __init__(self, arch="dilated", n_in=16, n_out=9):
        super().__init__()
        self.spec = ARCHS[arch]
        self.conv = nn.ModuleList()
        self.bn = nn.ModuleList()
        c = n_in
        for (co, k, s, d) in self.spec:
            self.conv.append(nn.Conv1d(c, co, k, stride=s, dilation=d, bias=False))
            self.bn.append(nn.BatchNorm1d(co))
            c = co
        self.fc = nn.Conv1d(c, n_out, 1)

    def columns(self, x):
        """(batch, 9, columns): the scores of every output column"""
        a = x.transpose(1, 2) / A_STEP
        for conv, bn in zip(self.conv, self.bn):
            a = bn(conv(a)).clamp(0, 255 / A_STEP)
        return self.fc(a)

    def forward(self, x):
        return self.columns(x).sum(dim=2)

    def fold_into(self, net):
        with torch.no_grad():
            for i, (conv, bn) in enumerate(zip(self.conv, self.bn)):
                g = bn.weight / torch.sqrt(bn.running_var + bn.eps)
                net.w[i].copy_(conv.weight * g[:, None, None])
                net.b[i].copy_(bn.bias - bn.running_mean * g)
            n = len(self.conv)
            net.w[n].copy_(self.fc.weight)
            net.b[n].copy_(self.fc.bias)
        return net


def _ste(x, q):
    return x + (q - x).detach()


class Net(nn.Module):
    def __init__(self, arch="strided", n_in=16, n_out=9):
        super().__init__()
        self.spec = ARCHS[arch]
        self.arch = arch
        self.w = nn.ParameterList()
        self.b = nn.ParameterList()
        c = n_in
        for (co, k, s, d) in self.spec + [(n_out, 1, 1, 1)]:
            w = torch.empty(co, c, k)
            nn.init.kaiming_normal_(w, nonlinearity="relu")
            self.w.append(nn.Parameter(w * 0.7))
            self.b.append(nn.Parameter(torch.zeros(co)))
            c = co
        self.quant = False

    def qw(self, i):
        w, b = self.w[i], self.b[i]
        if not self.quant:
            return w.clamp(-128 / W_STEP, 127 / W_STEP), b
        wq = torch.round(w * W_STEP).clamp(-128, 127) / W_STEP
        bq = torch.round(b * B_STEP).clamp(-32768, 32767) / B_STEP
        return _ste(w, wq), _ste(b, bq)

    def forward(self, x):
        """x: (batch, frames, 16) band levels as numbers 0..255.  Returns
        (batch, 9): the scores summed over the columns (* 2048 = the integers)."""
        return self.columns(x).sum(dim=2)

    def columns(self, x):
        """(batch, 9, columns): the scores of every output column"""
        a = x.transpose(1, 2) / A_STEP
        n = len(self.spec)
        for i, (co, k, s, d) in enumerate(self.spec):
            w, b = self.qw(i)
            acc = F.conv1d(a, w, b, stride=s, dilation=d)
            a = acc.clamp(0, 255 / A_STEP)
            if self.quant:
                a = _ste(a, torch.floor(acc * A_STEP).clamp(0, 255) / A_STEP)
        w, b = self.qw(n)
        return F.conv1d(a, w, b)

    def export(self):
        """The integer weights: a list of (w int8 [out, in, k], b int16 [out], stride, dilation)."""
        out = []
        for i, (co, k, s, d) in enumerate(self.spec + [(0, 1, 1, 1)]):
            w = torch.round(self.w[i].detach() * W_STEP).clamp(-128, 127).cpu().numpy().astype(np.int8)
            b = torch.round(self.b[i].detach() * B_STEP).clamp(-32768, 32767).cpu().numpy().astype(np.int16)
            out.append((w, b, s, d))
        return out

    def n_weights(self):
        return sum(w.numel() + b.numel() for w, b in zip(self.w, self.b))


def leaky(cols, quant):
    """The chip's running score, s = s - (s >> 2) + column score, for every
    column.  cols: (batch, 9, columns) real scores.  With quant the shift is
    the integer one (on the scores * 2048), passed straight through for the
    gradient."""
    s = torch.zeros_like(cols[:, :, 0])
    out = []
    for t in range(cols.shape[2]):
        if quant:
            si = s * B_STEP
            s = _ste(s * 0.75, (si - torch.floor(si / 4)) / B_STEP) + cols[:, :, t]
        else:
            s = s * 0.75 + cols[:, :, t]
        out.append(s)
    return torch.stack(out, dim=2)


def column_frames(spec):
    """(first, step): output column j ends at input frame first + step * j."""
    rf, jump = 1, 1
    for (co, k, s, d) in spec:
        rf += (k - 1) * d * jump
        jump *= s
    return rf - 1, jump


def infer_int(layers, x, columns=False):
    """Integer inference with numpy, independent of torch.  layers: from
    Net.export().  x: uint8 (clips, frames, 16).  Returns int64 (clips, 9),
    or with columns=True (clips, 9, columns)."""
    a = np.asarray(x, dtype=np.int64).transpose(0, 2, 1)             # (clips, channels, frames)
    for li, (w, b, s, d) in enumerate(layers):
        w = w.astype(np.int64)
        co, ci, k = w.shape
        t_out = (a.shape[2] - d * (k - 1) - 1) // s + 1
        acc = np.zeros((a.shape[0], co, t_out), dtype=np.int64)
        for j in range(k):
            seg = a[:, :, j * d: j * d + (t_out - 1) * s + 1: s]      # (clips, ci, t_out)
            acc += np.einsum("oc,nct->not", w[:, :, j], seg)
        acc += b.astype(np.int64)[None, :, None]
        if li == len(layers) - 1:
            return acc if columns else acc.sum(axis=2)
        a = np.clip(acc >> SHIFT, 0, 255)
