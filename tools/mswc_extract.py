"""mswc_extract.py OUTDIR < en.tar.gz   (a stream: curl ... | python mswc_extract.py data/mswc)

Reads the Multilingual Spoken Words Corpus English audio archive
(https://storage.googleapis.com/public-datasets-mswc/audio/en.tar.gz, 35 GB)
as a stream and keeps only the words this project uses: the keywords in full,
and up to CAP clips each of words that sound like them and of common words,
for the "unknown" class.  Nothing but the kept clips is written to disk."""
import sys, os, tarfile

KEYWORDS = ["red", "green", "blue", "yellow", "white", "off",    # "on" is too short for the corpus
            "pink", "purple", "orange", "start", "stop",        # the second word set
            "tiny", "tape", "voice"]                            # the third: "tiny", "voice", and "tapeout" (made from "tape" and "out")
SOUND_ALIKE = """read bread head said bed dead fed led wed rest ready
    clean queen screen been grain green grin greet agree three
    blew glue true through you two blood black blow bloom
    hello fellow follow yell mellow jello yes
    right write light night wait why wife quite wide while wine wipe wise
    often office offer of awful cough soft
    one and own under upon only once want wand done gone dawn john
    think thing drink link pick king bank thank big pig
    people person purpose paper perfect apple couple purse
    range strange change arrange origin foreign morning around army or
    star started starts state step stock stopped shop top stuff staff stand store story
    out time type timing typing shiny table take taken tight title kind mind line fine shout doubt
    voices choice noise boys boy void point""".split()
COMMON = """that with have this from they would there their what about which when
    make like time just know take people into year your good some could them
    other than then look come over think also back after work first well even
    because these give most house water never again every great where much
    before little found still should world small place such went same another""".split()
CAP = 1500

out = sys.argv[1]
keep = {w: None for w in KEYWORDS}
keep.update({w: CAP for w in SOUND_ALIKE + COMMON if w not in keep})
# a later run for more words: what is there already is left alone
have = set(os.listdir(out)) if os.path.isdir(out) else set()
keep = {w: c for w, c in keep.items() if w not in have}
print("keeping", " ".join(sorted(keep)), flush=True)
count = {}
seen = 0
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz") as tar:
    for m in tar:
        if not m.isfile():
            continue
        seen += 1
        parts = m.name.split("/")          # en/clips/<word>/<file>.opus
        w = parts[-2]
        if w in keep and (keep[w] is None or count.get(w, 0) < keep[w]):
            d = os.path.join(out, w)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, parts[-1]), "wb") as f:
                f.write(tar.extractfile(m).read())
            count[w] = count.get(w, 0) + 1
        if seen % 500000 == 0:
            print(seen, "clips read,", sum(count.values()), "kept", flush=True)
print("done:", seen, "clips read")
for w in sorted(count):
    print(w, count[w])
