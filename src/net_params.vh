// Written by tv/hw.py from the trained network: do not edit.
// 6 layers, 880 bytes of RAM, 53458 bytes of flash
localparam TV_NL = 6;
localparam [23:0] TV_THRESHOLD = 24'd4096;
localparam [9:0] TV_FE_BASE = 10'd880;   // the front end's filter state: 16 bands x 9 bytes
function [6:0] tv_cin(input [2:0] l);
  case (l)
    3'd0: tv_cin = 7'd15;
    3'd1: tv_cin = 7'd63;
    3'd2: tv_cin = 7'd63;
    3'd3: tv_cin = 7'd63;
    3'd4: tv_cin = 7'd63;
    3'd5: tv_cin = 7'd63;
    default: tv_cin = 7'd0;
  endcase
endfunction
function [6:0] tv_cout(input [2:0] l);
  case (l)
    3'd0: tv_cout = 7'd63;
    3'd1: tv_cout = 7'd63;
    3'd2: tv_cout = 7'd63;
    3'd3: tv_cout = 7'd63;
    3'd4: tv_cout = 7'd63;
    3'd5: tv_cout = 7'd8;
    default: tv_cout = 7'd0;
  endcase
endfunction
function [0:0] tv_k3(input [2:0] l);
  case (l)
    3'd0: tv_k3 = 1'd1;
    3'd1: tv_k3 = 1'd1;
    3'd2: tv_k3 = 1'd1;
    3'd3: tv_k3 = 1'd1;
    3'd4: tv_k3 = 1'd1;
    3'd5: tv_k3 = 1'd0;
    default: tv_k3 = 1'd0;
  endcase
endfunction
function [0:0] tv_s2(input [2:0] l);
  case (l)
    3'd0: tv_s2 = 1'd0;
    3'd1: tv_s2 = 1'd1;
    3'd2: tv_s2 = 1'd0;
    3'd3: tv_s2 = 1'd1;
    3'd4: tv_s2 = 1'd1;
    3'd5: tv_s2 = 1'd0;
    default: tv_s2 = 1'd0;
  endcase
endfunction
function [9:0] tv_ibase(input [2:0] l);
  case (l)
    3'd0: tv_ibase = 10'd0;
    3'd1: tv_ibase = 10'd48;
    3'd2: tv_ibase = 10'd240;
    3'd3: tv_ibase = 10'd432;
    3'd4: tv_ibase = 10'd624;
    3'd5: tv_ibase = 10'd816;
    default: tv_ibase = 10'd0;
  endcase
endfunction
function [23:0] tv_fbase(input [2:0] l);
  case (l)
    3'd0: tv_fbase = 24'd0;
    3'd1: tv_fbase = 24'd3200;
    3'd2: tv_fbase = 24'd15616;
    3'd3: tv_fbase = 24'd28032;
    3'd4: tv_fbase = 24'd40448;
    3'd5: tv_fbase = 24'd52864;
    default: tv_fbase = 24'd0;
  endcase
endfunction
function [15:0] tv_coef(input [3:0] band, input [1:0] sel);
  case ({band, sel})
    {4'd0, 2'd0}: tv_coef = 16'h017c;
    {4'd0, 2'd1}: tv_coef = 16'h7c9d;
    {4'd0, 2'd2}: tv_coef = 16'hc2f7;
    {4'd1, 2'd0}: tv_coef = 16'h01b0;
    {4'd1, 2'd1}: tv_coef = 16'h7b8a;
    {4'd1, 2'd2}: tv_coef = 16'hc361;
    {4'd2, 2'd0}: tv_coef = 16'h01ec;
    {4'd2, 2'd1}: tv_coef = 16'h79ee;
    {4'd2, 2'd2}: tv_coef = 16'hc3d9;
    {4'd3, 2'd0}: tv_coef = 16'h0231;
    {4'd3, 2'd1}: tv_coef = 16'h779b;
    {4'd3, 2'd2}: tv_coef = 16'hc461;
    {4'd4, 2'd0}: tv_coef = 16'h027e;
    {4'd4, 2'd1}: tv_coef = 16'h7456;
    {4'd4, 2'd2}: tv_coef = 16'hc4fb;
    {4'd5, 2'd0}: tv_coef = 16'h02d5;
    {4'd5, 2'd1}: tv_coef = 16'h6fd3;
    {4'd5, 2'd2}: tv_coef = 16'hc5aa;
    {4'd6, 2'd0}: tv_coef = 16'h0337;
    {4'd6, 2'd1}: tv_coef = 16'h69b6;
    {4'd6, 2'd2}: tv_coef = 16'hc66e;
    {4'd7, 2'd0}: tv_coef = 16'h03a6;
    {4'd7, 2'd1}: tv_coef = 16'h6191;
    {4'd7, 2'd2}: tv_coef = 16'hc74c;
    {4'd8, 2'd0}: tv_coef = 16'h0423;
    {4'd8, 2'd1}: tv_coef = 16'h56e4;
    {4'd8, 2'd2}: tv_coef = 16'hc846;
    {4'd9, 2'd0}: tv_coef = 16'h04af;
    {4'd9, 2'd1}: tv_coef = 16'h4929;
    {4'd9, 2'd2}: tv_coef = 16'hc95e;
    {4'd10, 2'd0}: tv_coef = 16'h054b;
    {4'd10, 2'd1}: tv_coef = 16'h37e0;
    {4'd10, 2'd2}: tv_coef = 16'hca97;
    {4'd11, 2'd0}: tv_coef = 16'h05fa;
    {4'd11, 2'd1}: tv_coef = 16'h22b0;
    {4'd11, 2'd2}: tv_coef = 16'hcbf4;
    {4'd12, 2'd0}: tv_coef = 16'h06bd;
    {4'd12, 2'd1}: tv_coef = 16'h099e;
    {4'd12, 2'd2}: tv_coef = 16'hcd79;
    {4'd13, 2'd0}: tv_coef = 16'h0794;
    {4'd13, 2'd1}: tv_coef = 16'hed5b;
    {4'd13, 2'd2}: tv_coef = 16'hcf28;
    {4'd14, 2'd0}: tv_coef = 16'h0881;
    {4'd14, 2'd1}: tv_coef = 16'hcfb8;
    {4'd14, 2'd2}: tv_coef = 16'hd102;
    {4'd15, 2'd0}: tv_coef = 16'h0985;
    {4'd15, 2'd1}: tv_coef = 16'hb424;
    {4'd15, 2'd2}: tv_coef = 16'hd30b;
    default: tv_coef = 16'h0000;
  endcase
endfunction
