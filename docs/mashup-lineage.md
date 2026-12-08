# Mashup lineage: what the practitioners actually do

Chris's ask, verbatim:

> Research the mashup artists I have in my collection. Look at interviews, stuff they have
> written, stuff that has been written about them, go back to the days when mashups were a
> hobby geek thing. And I'm not just talking about those corny radio mashups. Look at my
> wacky-ass music collection. It's very idiosyncratic, but it is definitely an individual taste.

This is the craft, not history for its own sake. The product is the rules in §3: each one says
what it constrains in `djset` (arranger, ranker, loop finder, effects chain, tutor) and how a test
could check it.

**Sourcing rule for this document.** Every quotation is verbatim and cited to a numbered source
in §5 with a URL and a date. Where a claim rests on a single interview it says so. Where the trail
is thin it says **thin** instead of being filled in. Where a rule is my inference rather than
something a practitioner stated, it says **hunch**. No lyrics are quoted, and no audio or
screenshots are reproduced.

Quotes were fetched live on 2026-12-08 unless marked otherwise. Lobsterdust's AMA was fetched on
2026-12-07 and is already in the repo at `primary-sources/lobsterdust-ama.md` [S1].

---

## 0. The collection, measured

The counts come from `~/.local/share/djset/lastfm/scrobbles.ndjson`: **44,036 plays, 6,506 distinct
artist+track pairs, 2,465 distinct artist strings.** The file also contains an undated import
(`uts` 1–29248) that is 29,248 of the rows; the dated plays are 14,788 and run 2008-09 → 2015-11.
Counts below sum every row, because the undated import is still listening history.

The merge rule is **case-insensitive substring match on the artist field, summing all variants**, so
`DJ Lobsterdust` and `Lobsterdust` count once, `dj BC` and `dj BC--The Beastles` count once, and
`Señor Coconut` / `Senor Coconut` count once. Multi-artist credit strings are included, which can
inflate a figure by a few plays. Treat every number here as ±1%.

### The acts the brief named, plus the ones it missed

| act | plays | variants that make up the number |
|---|---:|---|
| Stereo Total | 866 | one artist string |
| Lemon Jelly | 443 | one |
| The Avalanches | 328 | `The Avalanches` 325 + `Avalanches` 3 |
| Eddy Duchin | 320 | `Eddy` 278 + `Eddie` 41 + one orchestra credit |
| The Gourds | 302 | `The Gourds` 255 + `Gourds` 47 |
| William S. Burroughs | 296 | solo 216 + `William Burroughs` 37 + with Laurie Anderson 35 + with Sonic Youth 5 |
| The Go! Team | 279 | one |
| Barry Gray | 268 | one |
| The Beta Band | 256 | 232 + `Beta Band` 24 |
| Nouvelle Vague | 235 | 225 + `Nouvelle Vague vs. PIL` 10 |
| **RIAA (Recording Industries Are Archaic)** | **225** | `RIAA` 223 + one long credit 2 |
| Hayseed Dixie | 214 | one |
| RJD2 | 178 | 176 + Aceyalone credit 2 |
| dj BC | 173 | 116 + Beastles 22 + Mashuptown credit 15 + a 14-play multi-artist credit line |
| Chenard Walcker | 173 | 140 + with Roy 'Chicky' Arad 33 |
| Ween | 165 | one |
| Martin Denny | 122 | one |
| Sun Ra | 120 | 60 + Blues Project 57 + Arkestra 3 |
| MC Honky | 119 | one |
| DJ Lobsterdust | 106 | 82 + `Lobsterdust` 24 |
| **Arty Fufkin** | **100** | one |
| Fatboy Slim | 96 | 95 + one vs. credit |
| Russ Columbo | 94 | one |
| George Cates | 93 | one |
| Walter Wanderley | 91 | one |
| DJ Earworm | 76 | 58 + two long credit strings 13 + `Earworm` 4 |
| Señor Coconut | 65 | 28 + 19 + orchestra 17 + conjunto 1 |
| Frank Zappa | 61 | one |
| DJ Food | 57 | one |
| Kid Koala | 54 | one |
| The Residents | 46 | 40 + Primus credit 4 (+2 false positives from `Presidents`) |
| Moondog | 32 | one |
| Party Ben | 29 | one |
| Girl Talk | 27 | one |
| Delia Derbyshire | 24 | one |
| Perrey / Kingsley | 23 | four spellings |
| Herb Alpert | 22 | Tijuana Brass 19 + 2 + 1 |
| Richard Cheese | 21 | one |
| Enoch Light | 18 | one |
| Go Home Productions | 14 | one |
| Tom Lehrer | 9 | one |
| DJ Shadow | 7 | one |
| Me First and the Gimme Gimmes | 6 | one |
| DJ Schmolli | 1 | one |
| Cut Chemist | 1 | a Mixmaster Mike credit |
| Coldcut | 1 | one |

Two things fall out of this table that the brief's list does not have:

- **RIAA is the heaviest mashup act in the collection (225 plays), and it is a tiki/exotica
  mashup project.** Its most-played tracks are `Cuz I Rock High` (34), `The Joy of Noise`
  (Public Enemy vs Apollo 100, 27), `Summertime samba` (20), `SKAwaii Five-0` (13), `The Tonga Hut`
  (13), from albums including *Recording Industries Are Archaic* and *Sounds For The Sun-Set*.
  That is not a radio mashup; it is your taste in one artist.
- **Arty Fufkin (100) and the credit-line mashups are real listening**, not trivia: `Creole Pour
  Moi` (Elvis vs Plastic Bertrand vs Banana, 49), `Primal Jeans` (Fatboy Slim vs Primal Scream, 40),
  `Kelly Wash the Cars` (`Air vs Missy vs Stakka Bo`, 58), `Count It Out` (`Alex C served up to you
  by Mashuptown.com`, 40).

### The clusters

Using the same substring rule, grouped. Membership is a judgement call, so it is listed rather
than asserted — you can move an act between clusters and the argument still reads:

| cluster | plays | share of 44,036 |
|---|---:|---:|
| **recontextualisation** (Nouvelle Vague, Hayseed Dixie, The Gourds, Richard Cheese, Me First, Señor Coconut, Stereo Total) | 1,709 | 3.9% |
| **plunderphonic / sample-as-instrument** (Avalanches, Lemon Jelly, Go! Team, Beta Band, Walcker, Kid Koala, DJ Food, DJ Shadow, RJD2, Burroughs, Derbyshire, Perrey/Kingsley, Moondog, Residents, Ween, Zappa, Sun Ra) | 2,545 | 5.8% |
| **mashup proper** (Lobsterdust, Earworm, Party Ben, Girl Talk, GHP, dj BC, MC Honky, Schmolli, RIAA, Arty Fufkin, the `vs.` credit lines) | ~968 | 2.2% |

The collection's spine is not the A-over-B mashup. It is **genre transfer**: bluegrass AC/DC,
bossa new wave, cha-cha Kraftwerk, lounge rap, a bluegrass "Gin and Juice", Hawaiian slack key,
Django, Segovia, exotica, French pop. The mashup acts are the smallest of the three clusters.

That is the finding that should shape the tool. The pool is already a set of successful
recontextualisations. A generator that only proposes "two records in the same key at the same
tempo" is proposing the thing you listen to least.

### Tonight's constraint, stated plainly

The on-disk library is the A-names (Chris's message, 2026-12-08): Air, Art Tatum, Artie Shaw,
Autechre, and no hip-hop. In the scrobble history those A-artists are Air 661, Segovia & John
Williams 505, Aleksi Virta 232, Art Tatum 218 (+ trio credits), Autechre 61, Artie Shaw 18,
plus Aretha Franklin 80, Al Green 55, Alice Cooper 70, A Tribe Called Quest 26.

So the lead pool tonight is jazz piano, classical guitar, smooth electronic, clarinet-led swing and
soul vocals — and the beds come from the existing hip-hop pool. Consequences:

- **Genre clash is free.** Every pairing satisfies the definition in R14 without trying.
- **Articulation is the risk, not the key.** Air is the classic low-articulation lead (sustained
  pads, soft onsets). Art Tatum is the opposite: dense, on-beat, articulate. Autechre is programmed
  and grid-exact but not groove-forward in the same way.
- **The lead is doing the meaning work.** A 1930s clarinet over a trap bed is a recontextualisation
  before a note is arranged. The arranger's job is to not waste it on a verse-only splice.

---

## 1. The lineage

Short and dense. Only the precedents that are load-bearing for the craft are here; the rest is
bibliography.

### 1.1 Pre-digital precedents that actually carry weight

- **1948 — musique concrète.** Pierre Schaeffer composes with recorded sound as raw material —
  looping, reversing, splicing — rather than with notes. The term and the practice date to 1948
  [S24]. This is the first statement of the thing a mashup does: a recording is material, not a
  finished object.
- **Summer 1959 — the cut-up.** Brion Gysin cuts newspaper pages and rearranges the sections;
  Burroughs writes it up as a method: "All writing is in fact cut-ups"; "You can not will
  spontaneity. But you can introduce the unpredictable spontaneous factor with a pair of scissors";
  "Cut-ups are for everyone" [S23]. The essay's own worked example is structural: cut a page down
  the middle and across, swap section four with section one and section two with section three, and
  "And you have a new page. Sometimes it says much the same thing. Sometimes something quite different"
  [S23]. That is the ancestor of the edit list, not of the sample.
- **1963 — Delia Derbyshire, BBC Radiophonic Workshop.** The *Doctor Who* theme is realised on tape
  by splicing and speed-changing recorded tones; Ron Grainer wrote it, Derbyshire built it [S34].
  In her own account the discipline is explicit: "one has to impose a discipline, and the
  discipline of number is an excellent discipline" [S22]. Tape splicing, hand-built loops, and
  mathematical constraint: the same three ingredients as a DAW session, without the DAW.
- **1969 — the Amen break.** The Winstons' `Amen, Brother`, B-side to `Color Him Father`, contains
  a six-second drum break by Gregory C. Coleman that is "widely considered to be the most-sampled recording in history" (1,862 uses, per WhoSampled)
  [S27][S28]. Coleman was paid session scale and died in 2006; a 2015 crowdfund finally paid the
  surviving band member [S27]. This is the commons the whole sample-based tradition stands on, and
  the clearest case that the value was created by reuse.
- **1968–71 — version culture.** Jamaican B-sides are pressed as `version` — the rhythm track with
  the vocal stripped — and King Tubby turns remixing those versions into dub, adding delay and
  reverb at his front-room studio after acquiring an MCI desk in 1971 [S25]. The remix as a
  separate, saleable record is a Jamaican invention a decade before the sampler. Selectors linking
  records by key, tempo and theme is the same lineage [S3, citing Levay].
- **1973–74 — the disco edit and the 12-inch.** Tom Moulton's extended edit of B.T. Express's
  `Do It Til You're Satisfied` (1973) is a candidate for the first dance remix; a shortage of 7-inch
  acetates in 1974 produces the 12-inch single; Don Downing's `Dream World` (1974) carries the first
  "disco break" [S26]. The edit is the unit: take the part that works, extend it, make a new form.

### 1.2 The geek era, 1983–2005

- **1983–85 — Double Dee & Steinski, *The Lessons*.** `Lesson 1` wins Tommy Boy's "Play That Beat"
  mastermix contest in 1983; `Lesson 2` and `Lesson 3` follow [S12][S33]. Built without a sampler:
  "By 1983 samplers were still an exotic toy and we couldn't afford one so I was using tape edits to
  emulate an Emulator!" [S12]. The technique that made the sound was punch-in looping on an 8-track
  [S12]. Coldcut's verdict on what they meant: "The Double Dee & Steinski records were iconic,
  because they showed, 'Yeah, this is actually how you [do this].' There were lessons" [S11].
- **1985–89 — John Oswald, plunderphonics.** The essay *Plunderphonics, or Audio Piracy as a
  Compositional Prerogative* (1985) argues the case from recognition: "The precarious commodity in
  music today is no longer the tune. A fan can recognize a hit from a ten-millisecond burst" [S13].
  The *Plunderphonic* CD follows in 1989, self-released in Canada and marked "not for sale" [S35].
  The Canadian recording industry's objection ends in a settlement in which Oswald hands over the
  remaining CDs and masters: "They would destroy them in some way — which turned out to be crushing
  them" [S14]. The 700 copies already distributed were not recalled [S14].
- **Late 1980s — Coldcut.** `Say Kids` and `Beats + Pieces` are the British cut-and-paste answer:
  records played *with*, not just played. "A disc jockey plays records, a DJ plays with records...
  you're actually re-arranging them and collaging them together" [S11]. The same interview names
  the economic condition of the geek era: cheap DIY technology created "creative space where people
  could experiment" [S11].
- **1991 — Negativland, *U2*.** A single built around about 35 seconds of a U2 song and a Casey
  Kasem rant; Island Records sues, the record is enjoined, and the case becomes the reference
  argument that "Art, they are fond of reminding us, is not a business" [S15]. The band's position, as reported: copyright should
  protect against bootlegging and pay for cover versions, and not much else [S15].
- **2000 — the name and the club.** The OED dates the musical sense of "mashup" to 2000; the first
  club night devoted to them opens in London in 2000 (King of Boots, renamed Bastard) [S3]. The
  contemporary genre is a UK 2000–2001 emergence [S3].
- **2001–02 — the chart breach and the clearance wall.** Richard X's Whitney/Kraftwerk bootleg
  `I Wanna Dance With Numbers` (2001) is the record that makes the form visible outside the
  underground: "A lot of the previous bootlegs up until then were house music, with a trad a
  cappella and tired 4/4 loop. Maybe what I did had the shock factor" [S2]. 2ManyDJs' *As Heard on
  Radio Soulwax Pt. 2* (2002) is the other one — and the correction to the folklore is worth
  recording: it was **not** pulled for uncleared samples. It was cleared, at a cost of "almost three
  years", "865 e-mails, 160 faxes and hundreds of phone calls", 187 tracks of which 114 were
  approved, 62 refused, 11 untraceable — and was still not released commercially in the United
  States [S3].
- **2002–04 — the community.** GYBO (Get Your Bootleg On) starts in February 2002 and becomes the
  primary meeting place for the international scene [S3]. Before it, in November 2001, Boomselection.info
  becomes the first blog dedicated to mashups — by the community's own account the first MP3 blog of any kind
  [S3]. Bootie opens in San Francisco in August
  2003, the first US mashup night [S3]. ccMixter launches in 2004 as a Creative Commons/Wired
  collaboration for openly licensed remixing [S29]. Some Assembly Required is interviewing the
  whole scene — Tape-beatles, People Like Us, Evolution Control Committee, The Freelance Hellraiser,
  Mark Vidler, Girl Talk — between 2002 and 2007 [S31].
- **2004–10 — the commercial peak of the form.** dj BC's *The Beastles* (2004), pulled at Apple Records' request [S41]; Girl Talk's
  *Night Ripper* (2006) [S5]; DJ Earworm's first *United State of Pop* (2007) [S8]; Girl Talk's
  *All Day* (2010) [S7]. Earworm's how-to book *Audio Mashup Construction Kit* (2007) is the
  scene's own attempt to write the method down [S3, citing Roseman 2007].

### 1.3 Now

- **2015 — the Amen break gets paid**, retroactively, by crowdfund [S27]. The commons is still
  unpaid by default.
- **2019 — stem extraction changes the material.** Earworm: "It's making part extraction much more
  straightforward, which opens up the creative potential" [S8]. The thing Lobsterdust said was
  impossible in 2013 — "sadly you can't use EQ to isolate individual elements of a song" [S1] — is
  the premise of this repo's surgery workstream.
- **2020s — the form is a constraint, not a genre.** Earworm's year-end mixes are built from a fixed
  set of 25–100 hits under a hard rule: "you must use the music that everyone, everyone knows" [S8]. That is
  the opposite of crate-digging, and it is worth understanding as a different game (see §4).

---

## 2. What the practitioners say

Grouped by the craft question they answer. Every quote is verbatim; the source and date are in
brackets.

### 2.1 Bed choice: what makes a record usable as a bed

**The bed is chosen for a loopable instrumental section, not for being a good song.**

- dj BC, on how he starts: "I'm constantly thinking about what's remixable. So, if I'm listening
  to something and it either reminds me of another song or if I'm listening to a tune that has a
  really great instrumental break or some looped part then I can say to myself that sounds great.
  Now that's a track that I want to try and see if I can do something with" [S3, phone interview
  2008-10-14].
- DJ Adrian, on why The Cure's `Close To Me` is a bed: "There's a lot of mashups with 'Close To Me'
  by The Cure and I can see why because it is a great beat. A lot of hip-hop tempo stuff fits right
  on top of it" [S3, phone interview 2008-11-11].
- Party Ben, on choosing a bed because the lead demanded it: "The song's insistent rhythm seemed to
  cry out for a progressive style remix, but of course I was too lazy to go and make my own beats,
  so I just went looking for some instrumental" [S10].

**The bed's source is the cheap record, not the hit.**

- Fred Deakin (Lemon Jelly): "The sound sources we were using came from car boot sales and charity
  shops. Not so much library music, more random 50p purchases — we sampled Nana Mouskouri on our
  first album" [S17].
- The Avalanches' *Since I Left You* is folklore-built from "more than 3,500 vinyl samples", and
  Robbie Chater's own framing is deliberately anti-competition: "just an attempt to find our own
  little corner of the musical universe, a spot where we could just do our own thing rather than be
  in competition with anyone else" [S16, Chater to triple J in 2013].

**A bed that only works in the verse is not a bed.**

- The Mysterious D: "it will work on the verses and not on the choruses, and that is a mistake
  people make all the time is that they will just release the mashup anyway. But you need to change
  the music when the vocals change or sometimes in a mashup the chorus doesn't work. You either need
  to cut something out, change something up, or give up on it" [S3].

### 2.2 Key and tempo

**Key and tempo are the entry ticket, not the decision.**

- dj BC, asked directly whether it is "just a matter of matching keys and tempos": "Those things,
  and also musical content, and vibe, and meaning. Really its a matter of trial and error and tons
  of fine-tuning" [S4, 2013-09-09].
- DJ Adrian: "you are doing more than just lining up beats, you are doing more than just lining up
  words and chords, you are rearranging, you are dealing with songcraft... you need to be not just a
  producer, you need to be an arranger, you need to understand songcraft, you have to understand
  key" [S3].
- Lobsterdust's heaviest job — Bee Gees vs Nelly — was not a key or tempo problem: "the original
  structure of 'Staying Alive' did not fit 'Hott In Here', it took many many experimenting and edits
  before it sounded cohesive" [S1].

**The vocal is the anchor and the pitch shift is small.**

- Mark Vidler (Go Home Productions): "What I normally do is get the vocal beat-mapped first. Once
  you have that set in Acid, you can shift the pitch infinitely without altering the tempo. You can
  do it in very fine increments. In early versions, you could only pitch it by a semitone. Normally
  these things are only a key out, or if you're lucky they're both in the same key" [S2, Dec 2004].
- Vidler on why theory beats brute force: "It does help if you've got a background in music and a
  bit of music theory, rather than just sitting with a whole pile of records and playing around for
  four hours until two fit together" [S2].

**Harmonic overlap is not the same as a matching key name.**

- Earworm on `If I Were A Boy` against `Free Fallin'`: "it wasn't so much the meaning as it was the
  chords. It isn't even the same chords, but many of the notes in the chords are the same, they
  really reminded me of each other" [S3, San Francisco, 2009-06-11].
- Earworm on the same problem as a data problem: "I have always really liked databases and going through large amounts of data to datamine and cherry pick. I love computer
  programming so I always thought of mashups as a data problem... it is not just key and tempo, it
  is chord progression, melody. In my ultimate world I would have every note within the song mapped
  out rhythmically and melodically and then be able to quantify how much does this material
  rhythmically coincide with this and how much does it coincide melodically, and the chords, and
  even what's the semantic meaning?" [S3].

**Out-of-key is a beginner's shortcut, and the practitioner says so.**

- Earworm, on his own early work: "I was still learning how to put things together, and in a way
  things were less challenging because I just let things be out of key where I wouldn't do that
  today" [S9, 2015-12-23].
- Earworm on the genre that resists it: "Rock 'n' roll is tough sometimes to mash up" [S9].
- Earworm on tempo as a moving target: "the tempos have just gotten much slower" — the decade ran
  from 120–130 BPM electro-pop to slow, mumbly hip-hop [S8].

### 2.3 What makes it land

**Both records have to change meaning. Recognition alone is not the effect.**

- Adrian on `Celeshake` (Kool & the Gang vs Ying Yang Twins): "it changes out the Ying Yang Twins to
  a degree that it makes their thuggish posing kind of ridiculous and at the same time gives Kool
  And The Gang some sort of bizarre street-cred. I don't know how, but even I, who ardently hated
  that song, now love it" [S3].
- Earworm on constructing the conflict: `If I Were A Boy` is "a girl complaining about this guy who
  is taking her for granted", `Free Fallin'` is a man singing about being free; "for her his freedom
  is just really annoying. So I said, this could be kind of a conflict, the male version and the
  female version" [S3].
- dj BC on lyrical interplay: "I had a nice instrumental of 'I Wish That It Would Rain'... I landed
  on 'Let It Rain'... I was like, oh, well Rain and Rain. So then at that point it's just a matter
  of what part to I want to be the verse, what am I going to do on the chorus. A lot of times I will
  try to have interplay between two different artists on the chorus in some way or another and how
  they lyrically complement each other" [S3].
- Girl Talk states the thesis as a defence: "It's not about who created this source originally,
  it's about recontexualizing — creating new music" [S5, 2006-08-29].
- Earworm's book states it as the reason the form is worth defending: "Mashups are just a bit more
  direct and honest about it" — about the fact that all music borrows (Earworm 2007: xvii, quoted
  in [S3]).

**The same mechanism, outside the A-over-B form: the cover as a change of frame.**

- Marc Collin (Nouvelle Vague) on the origin: hearing Gloria Jones's original of `Tainted Love` and
  thinking it was a cover of Soft Cell — "Is this the original version? Or did someone make a really
  well-done, '60s-style cover of the Soft Cell song?" — and wanting to do that to new wave [S18,
  2026-05-19]. The pleasure is the listener's lost certainty about which version is the song; he
  notes that part of the audience does not know the songs are covers at all [S18].
- John Wheeler (Hayseed Dixie) on the political use of the frame: after David Cameron named The
  Jam's `Eton Rifles` as a favourite, "it occurred to me that maybe Dave had never actually listened
  to the words. So I figured I'd do a version where the words couldn't possibly be misunderstood"
  [S19, 2013-01-15].
- Uwe Schmidt (Señor Coconut) on why the joke needs the listener's frame: on Kraftwerk's *Man
  Machine* cover, "I didn't understand what was ironic or funny about it until much later. That only
  works if you think about it in terms of existing cultural stereotypes" [S20, 2013-04-11].

**Structure and form are the arrangement's job.**

- Fred Deakin on `The Staunton Lick`: "To start with, we weren't convinced by the track because all
  we had was a groove. The spoken sample was the real breakthrough. I said, 'What if this is the
  whole record? That it's not about the riffs, but about the guy talking about the riffs?' Then the
  tempo changes, the slow lead in — and slow finish — gave the piece a beginning, middle and end"
  [S17].
- Lobsterdust on the same problem at the mix level: "not so obvious combinations are what makes a
  good mashup" [S1], and the work is mostly mental — "90% of making mashups happens in your head
  not in the computer" [S1].

### 2.4 What is cheap

**The acapella-over-instrumental shortcut is named as lazy by a practitioner, not by a critic.**

- Coldcut: "It's a lot easier to slap an a cappella over the mix than it is to write a song and get
  a vocalist, so there's a kind of lazy approach to DJing" [S11, interview conducted 1999].
- Richard X on the state of the form before him: "A lot of the previous bootlegs up until then were
  house music, with a trad a cappella and tired 4/4 loop" [S2].

**Same-genre blending is not a mashup; it is a megamix.**

- dj BC on Giles Martin's *Love*: "they are not really mashups per say, there is no genre clash or
  artist clash there. They are more like Beatles megamixes" [S4]. His definition is blunt: "It's not
  a cover, its not a new version, it's a mashup, which is a mashup" [S4].

**Releasing the 70% version is the tell.**

- Adrian: "it is really frustrating to have something that works like seventy percent of the time
  and you just want to release it because those parts that work are so great, but it just falls
  apart in the chorus or it falls apart in the bridge. That was one thing that we learned, that
  self-editing is really important. But we released that mashup. It was out for about a week before
  we pulled it... it has become known amongst ourselves as 'Somebody Key Clashed Me'" [S3].
- Party Ben, on his own clichés: "Two songs that were already overused to the millionth degree in
  mashuppery... a veritable cliche-plosion" [S10]; and on a hit he thought was bad: "I was
  dismissive of this when I first made it in 2007, mostly because the DIY acapella I used of
  'Umbrella' has sound quality issues, but nobody seemed to mind" [S10]. The idea carried a
  technically compromised render — which is the opposite of the corny failure, where the render is
  clean and the idea is absent.

**Girl Talk does not consider himself a mashup artist, and says why.**

- "I don't seek out mashups. I'm associated with the whole mashup movement, and it's too bad
  because I'm not a huge fan of them" [S5]. His own lineage claim is to collage: "I've always just
  considered my music to be sound collage... plunderphonics-influenced... Plunderphonics is a genre
  created by John Oswald, who is basically my biggest influence outside of the pop music world"
  [S6, 2007-02].
- His working method is a library, not a pairing: "I sample bits and pieces from songs everyday and
  then catalog them. When preparing for live shows, I go through the sample catalog and mess around
  to see what can fit together" [S6].

### 2.5 What the practitioners do not say

None of them talk about a scalar "energy" score. They talk about **songcraft, key, structure,
meaning, vibe, and whether the chorus survives**. dj BC's list is the closest thing to a ranking
vocabulary in the sources — "musical content, and vibe, and meaning" [S4] — and it is not a number.

That matters for the ranker: the 12-dimension lattice in `docs/inventive-pairing-math.md` is our
invention, not theirs. It can still be the right engineering choice, but it should not be
mistaken for the practitioners' model. Their model is: does the form work, does the meaning shift,
and did you have the discipline to throw it away.

---

## 3. The rules

Each rule states what it constrains in `djset` and how a test could check it. Status is one of
**measured** (we have numbers), **sourced** (a practitioner states it), **hunch** (my inference
from the sources, not stated by anyone).

Module names are the ones on `main` today: `djset/mashup` (`build.py`, `phrase.py`, `loopbed.py`,
`ratio_plan.py`), `djset/loops` (`propose.py`, `score.py`, `metrics.py`), `djset/taste`
(`ledger.py`), `djset/mix` (`sequence.py`, `transition.py`, `keylock.py`, `dsp.py`),
`djset/render/measure.py`, `djset/analyze` (`key.py`, `tempo.py`, `structure.py`). The effects
chain is W17's `djset/effects`; it has not landed on `main` at the time of writing, so rules that
touch it say so.

### R1 — A bed is a loopable, beat-forward instrumental section, not a track

**Rule.** The loop finder's candidate predicate is a window of at least 8 bars with a stable beat
grid, a detectable instrumental body, and seam-safe wrap. "This is a good song" is not a predicate.

**Evidence.** dj BC hears "a really great instrumental break or some looped part" [S3]; Adrian
takes a bed because "it is a great beat" that hip-hop tempo "fits right on top of" [S3].

**Constrains.** `djset/loops/propose.py` (window enumeration), `djset/loops/score.py` (`gate`),
`djset/mashup/loopbed.py` (`tile_from_proposal`, `seam_metrics`).

**Test.** For a fixture set of 20 beds, assert every emitted proposal has `n_bars >= 8`,
`metrics.pulse_alignment` above the gate floor, `metrics.edge_residue_db` below the click floor,
and `seam_metrics()['click_db_max']` at its −180 dB floor; assert every suppressed window carries
its reason in `gated_by_reason`; assert a rubato fixture emits zero proposals.

**Status.** sourced + measured.

### R2 — Key and tempo are gates, not scores

**Rule.** A candidate must pass a key/tempo gate (R4/R5) to be rendered, but passing it must not
add ranking points. The ranker orders candidates on the other operators (contrast, surprise,
articulation, meaning); a perfect key match is worth zero.

**Evidence.** dj BC: "Those things, and also musical content, and vibe, and meaning" [S4];
Adrian: "you are doing more than just lining up beats" [S3]; Lobsterdust's heaviest job had no
key/tempo problem at all [S1].

**Constrains.** the pairing ranker (`docs/inventive-pairing-math.md` §2.2–2.5), `MashupSpec`
construction.

**Test.** Two synthetic candidates identical except that one has an exact key match and one has a
semitone shift inside tolerance: assert the ranker scores them within ε of each other. Then
assert a pair with perfect key/tempo but low articulation and no meaning shift ranks below a
shifted pair with both.

**Status.** sourced. The specific ε is a hunch; start at 0 and widen only if the ledger disagrees.

### R3 — The lead is the anchor; pitch the lead to the bed

**Rule.** Tempo-map and pitch the lead to the bed's grid. Never transpose the bed to meet the lead.
The bed is the reference clock and the reference tonic.

**Evidence.** Vidler: "get the vocal beat-mapped first... you can shift the pitch infinitely
without altering the tempo" [S2]. The whole bootleg tradition is acapella-to-instrumental, not the
reverse [S3].

**Constrains.** `djset/mix/keylock.py` (`stretch_ratio_for_key`), `djset/mashup/ratio_plan.py`
(`plan_ratio`), `build_mashup`.

**Test.** Render a fixture pair with a 40-cent key delta; assert the bed's pitch track is unchanged
sample-for-sample against a no-shift render, and the lead's is shifted by 40 cents. Assert
`plan_ratio` never emits a bed-side pitch operation.

**Status.** sourced + measured.

### R4 — One semitone is the normal shift; out-of-key is refused by default

**Rule.** Default accepted key delta is ±100 cents. Larger shifts require an explicit override
that is logged with the render. "I let it be out of key" is not a style setting.

**Evidence.** Vidler: "Normally these things are only a key out, or if you're lucky they're both in
the same key" [S2]. Earworm: "I just let things be out of key where I wouldn't do that today" [S9].

**Constrains.** `ratio_plan.plan_ratio`, the key gate in `djset/analyze/key.py` consumers,
`djset/mix/transition.py` (`harmonic_relation`).

**Test.** Corpus test: for every accepted pair in the ledger, assert `|cents| <= 100` unless the
event carries `override: out_of_key`. Unit test: a 150-cent pair is rejected with a named reason,
not silently ranked lower.

**Status.** sourced. The exact 100-cent line is a hunch; the evidence supports "about one
semitone", not the precise boundary.

### R5 — Harmonic overlap, not key name, is the harmonic test

**Rule.** Score harmonic compatibility from chroma/chord-profile overlap (shared chord tones,
progression similarity), not from key-label equality. Two records in different keys can pass; two
in the same key can fail.

**Evidence.** Earworm on `If I Were A Boy` / `Free Fallin'`: "It isn't even the same chords, but
many of the notes in the chords are the same" [S3].

**Constrains.** the ranker's LOCK/harmony feature; `djset/analyze/key.py` chord profiles;
`docs/inventive-pairing-math.md` §2.3.

**Test.** Fixture: the known-good cross-key pair must score above a random same-key pair on the
harmony feature, with the key gate satisfied for both. Regression: the feature is deterministic
across runs on the same files.

**Status.** sourced + hunch (the metric is ours).

### R6 — Popularity is not a prior

**Rule.** The ranker must not reward chart position, play count, or familiarity. If popularity is
used at all it is a separate, explicit mode (the Earworm mode, §4), never a default weight.

**Evidence.** The collection is built from 50p records and 3,500 obscure samples [S17][S16]; the
mashup acts are the smallest cluster in the history (§0). Earworm's "everyone knows" rule is the
exception that proves it — a deliberate constraint, not a taste [S8].

**Constrains.** library features in `djset/loops/features.py`, ranker inputs.

**Test.** Two candidates identical except for a synthetic popularity field: assert identical
scores. Assert no ranker feature reads a popularity column (grep-level test on the feature list).

**Status.** sourced + hunch (the "no popularity" rule is my reading of the evidence).

### R7 — Articulation is a label, never a filter

**Rule.** Compute the lead's on-beat onset energy (beat-synchronous onset share, ±40 ms). Below the
keeper floor it gets `low_articulation` and is rendered and labelled, not dropped.

**Evidence.** The repo's own measurement: no keeper below 0.479, corpus p25 0.436, and the
sustained-string leads failed twice [docs/inventive-pairing-math.md §2.11]. Practitioner side:
Adrian's beds are chosen for "a great beat" [S3]; nothing in the interviews supports deleting a
pairing on texture alone.

**Constrains.** ranker label, `djset/loops/metrics.py`, render metadata.

**Test.** Existing articulation test stays green; add an assertion that a `low_articulation`
candidate is still emitted with the label and still renderable. Assert the label never appears in
the reject-reason enum.

**Status.** measured (14 pairs) + hunch (that it generalises).

### R8 — The chorus is the release test

**Rule.** A candidate passes only if the *chorus and bridge* work, not just the verse. The arranger
must evaluate every section pair, and a verse-only success is a fail with reason
`chorus_collapse`.

**Evidence.** Mysterious D: "it will work on the verses and not on the choruses, and that is a
mistake people make all the time" [S3]; Adrian's `Somebody Key Clashed Me` was pulled after a week
[S3].

**Constrains.** `djset/mashup/phrase.py` (`collision_score`, `choose_lead_start`),
`djset/analyze/structure.py`, the arranger's section mapping.

**Test.** Fixture pair that aligns on the verse and clashes on the chorus: assert the gate returns
`chorus_collapse` and the slot is not recorded as a keeper. Assert the inverse fixture passes.

**Status.** sourced. The section detector's accuracy is the open risk; test it separately against
labelled sections.

### R9 — Form comes from the arrangement, not the loop

**Rule.** Both sides get a section map (intro / verse / chorus / bridge / outro with bar counts),
and the arranger emits a monotone section order with no orphan bars. The output is a song form, not
a loop with a fade.

**Evidence.** Lobsterdust's Bee Gees/Nelly failure was structural [S1]; Deakin's `Staunton Lick`
needed "a beginning, middle and end" [S17]; Adrian: "you are rearranging... you need to be an
arranger" [S3].

**Constrains.** `MashupSpec`/`Layer` (currently two-layer, excerpt-based),
`djset/mix/sequence.py`, `djset/analyze/structure.py`.

**Test.** On two labelled fixtures, assert section boundaries land on bar lines, the mapped order
is monotone (no section used twice out of order), and every output bar belongs to exactly one
section. Golden-file: a fixed project's section map is pinned.

**Status.** sourced; the implementation is the biggest gap in the tool (see
`docs/mashup-techniques.md` method 2).

### R10 — Drop and trade: gaps are techniques

**Rule.** The arranger must be able to drop a layer for a bar (or trade fours), and a gap must
render click-free. The edit list is the unit: `(source, in_bar, out_bar, gain)`.

**Evidence.** Lobsterdust's layers and multitracks [S1]; Party Ben's set-level shape — "get in at
dance tempo, slow down for some MIA, speed back up to dance tempo" [S10].

**Constrains.** the sequencer / edit list (not yet modelled; `djset/mix/project.py` models adjacent
transitions, not overlaps), `seam_metrics`.

**Test.** Render a fixed edit list with a one-bar gap on each side; assert seam residue below the
click threshold at both edges and byte-identical output across two runs.

**Status.** sourced; implementation pending.

### R11 — The sample can be the concept; the arrangement supplies the form

**Rule.** A spoken or found sample may define what the piece is about, but the tempo map and
section boundaries must carry the form. Do not let a single loop stand in for a structure.

**Evidence.** Deakin's `Staunton Lick` — the spoken sample was "the real breakthrough", and the
tempo changes gave it a beginning, middle and end [S17].

**Constrains.** `djset/mix/timeline.py` (tempo map), `project.py`.

**Test.** A fixture project with a spoken sample and two tempo changes: assert the tempo map is
monotone in time, section boundaries on bar lines, and the render's beat grid matches the map
within the placement tolerance.

**Status.** hunch (one clear case; not a law).

### R12 — Meaning shift is the target, and the tutor must prove it from the texts

**Rule.** The ranker carries a "meaning" feature: do the two lyrics/sections change each other
(conflict, agreement, irony, frame reversal)? The tutor's explanation of a pairing must be computed
from the two records' text/attribute evidence, never a stored sentence.

**Evidence.** Adrian's `Celeshake` (mutual recontextualisation) [S3]; Earworm's male/female
conflict [S3]; Collin's direction-confusion [S18]; Wheeler's frame reversal [S19].

**Constrains.** ranker, `djset/taste` features, the MCP tutor (`track_explain`,
`transition_inspect`).

**Test.** A labelled fixture set of pairs with expected meaning shift (present/absent): assert the
feature separates them better than chance. Tutor test: change a fixture's lyric tokens and assert
the explanation changes; assert no stored prose is served.

**Status.** hunch. There is no metric yet; this rule says what the metric must do, not how to
compute it.

### R13 — Lyrical interplay and titles are craft, not decoration

**Rule.** Candidate metadata must carry lyric tokens and section labels so interplay can be scored;
titles are generated deterministically from the pairing and never invented as a joke substitute for
the pairing.

**Evidence.** dj BC: "I am thinking about lyrical content, clever titles, lyrics that interplay
with each other... clever in addition to sounding good" [S3]; "Rain and Rain" [S3].

**Constrains.** `djset/mashup/naming.py`, candidate metadata, the tutor.

**Test.** `naming.label` is deterministic and covered by the existing naming tests; add a test that
a candidate without lyric evidence cannot be scored on interplay (returns `unknown`, not 0).

**Status.** sourced.

### R14 — Genre clash is the definition

**Rule.** A "mashup" proposal must cross genre or artist worlds. A same-genre blend is labelled
`megamix` and excluded from mashup proposals.

**Evidence.** dj BC: `Love` is "not really mashups per say, there is no genre clash or artist clash
there" [S4]; the collection's spine is genre transfer (§0).

**Constrains.** candidate classification, CLI output labels, the tutor's vocabulary.

**Test.** Same-genre fixture pair → `megamix`; cross-genre pair → `mashup`. Assert the label is a
pure function of the two records' genre attributes, with `unknown` handled explicitly.

**Status.** sourced.

### R15 — Every candidate and every reject reason is recorded

**Rule.** The batch runner writes one ledger event per candidate: shown, keep, reject, or note,
with a named reason. Nothing is dropped silently. Throughput of rejected ideas is the instrument.

**Evidence.** Lobsterdust: "90% of the time they don't work... I'll usually try 20-30 songs before I
lock in on something" [S1]. The current ledger already does this: 58 events, 36 shown, 9 keep,
9 reject, 4 note.

**Constrains.** `djset/taste/ledger.py`, the batch CLI.

**Test.** Run a batch of N candidates with a stub ranker; assert N events, every reject has a
reason from the enum, and `replay()` reconstructs the same state.

**Status.** sourced + already implemented.

### R16 — Never ship unjudged

**Rule.** A slot with no verdict is `unjudged`, never `keep`. Only a human ear (Chris's) moves a
slot to keep, and the ledger records when (`at`).

**Evidence.** Adrian's self-editing rule [S3]; the repo's own ledger semantics: `replay()` leaves
`verdict` as `None` and `shown_unjudged()` lists those rows, while `implicit_rejects()` is opt-in
with a date cutoff so a fresh batch is never scored as rejected before it has been heard.

**Test.** Assert `replay()` treats a shown-without-verdict slot as unjudged; assert the report
prints unjudged slots separately; assert no code path writes `keep` without a verdict event; assert
`implicit_rejects()` refuses to run without `shown_before`.

**Status.** sourced.

### R17 — Constraint beats options

**Rule.** Bounded candidate counts per session, a one-bed-many-leads mode as the default working
mode, and forced decisions at each stage. Options are the enemy of finishing.

**Evidence.** Double Dee: working in a constrained tape workflow "forces you to make on the spot
decisions on levels, eq, efx, sub mixing. It's more difficult now having today's options getting in
the way of making a final decision" [S12]. Oswald's analytical trick — playing LPs at 78 rpm so
"the structure would come into focus" [S14] — is the same idea applied to listening: change one
constraint and the structure becomes visible.

**Constrains.** CLI defaults, batch runner, session model.

**Test.** Assert the default batch size is bounded and configurable; assert a `--one-bed` mode
exists and produces N leads over one bed; assert no command defaults to "all pairs".

**Status.** sourced.

---

## 4. What is not worth doing

Chris said it plainly: not the corny radio mashups. This section says what that is, because
"corny" is a judgement and the doc should name the craft difference rather than assume it.

### The corny radio mashup, defined

Three markers, any one of which is enough:

1. **No arrangement.** One loop, held for three minutes, with the lead's verse playing against the
   bed's chorus and nobody noticing. The form is the loop.
2. **No meaning shift.** The only effect is recognition: "oh, I know both of those." Nothing either
   record says is changed by the other. This is the karaoke failure — the pleasure is the
   familiarity, not the pairing.
3. **The 70% release.** It falls apart in the chorus and it is released anyway. The key clash or the
   structural mismatch is audible and shipped.

The craft reasons, from practitioners rather than critics:

- **The shortcut is the method.** Coldcut names the acapella-over-the-mix move as "a kind of lazy
  approach to DJing" [S11]. Richard X names its ancestor: "a trad a cappella and tired 4/4 loop"
  [S2].
- **Same-genre blending is a different product.** dj BC: no genre clash, no artist clash, "more
  like Beatles megamixes" [S4].
- **The tell is the release.** Adrian's `Somebody Key Clashed Me` is the cautionary case: the parts
  that work are seductive, and the discipline is to pull it [S3].
- **The audience knows.** Earworm's own early mixes "just let things be out of key"; he would not
  do that today [S9]. The corny version is the one that never acquired the standard.

### What is not the corny thing (and should not be dismissed with it)

- **Earworm's year-end medley.** It is arrangement-heavy, key-disciplined, and built under a hard
  constraint — "you must use the music that everyone, everyone knows" [S8]. It is a different game: a summary
  of a year, not a pairing. It can be good at its game and still not be what this tool is for.
- **The *Love* album / same-artist megamix.** Legitimate craft, different object: no clash, so no
  recontextualisation [S4].
- **Covers and versions.** Nouvelle Vague, Hayseed Dixie, Señor Coconut, Richard Cheese are not
  mashups at all — they are genre transfers performed by musicians [S18][S19][S20]. The collection
  says they are the spine, and the arranger's meaning feature (R12) is trying to capture the same
  effect with records instead of players.
- **A 20-minute, one-bed mix.** Adrian's Cure bed took 20 minutes and was done — because the chorus
  worked [S3]. Speed is not the tell; the chorus is.

### The test that separates them

Ask three questions of any render, in order:

1. Does the chorus work, or only the verse? (R8)
2. Does either record mean something different afterwards? (R12)
3. Would you cut the part that fails, or ship it? (R16)

Any "no" on 1 or 2, or a "ship it" on 3, is the corny version regardless of how clean the render is.

---

## 5. Sources

All accessed 2026-12-08. Dates are the publication date where the page states one; "undated" means
the page carries no date and I did not infer one.

| # | source | URL | date | supports |
|---|---|---|---|---|
| S1 | DJ Lobsterdust, r/mashups AMA (in repo: `primary-sources/lobsterdust-ama.md`) | https://www.reddit.com/r/mashups/comments/139ev7/hi_there_rmashups_im_lobsterdust_ive_been/ (Wayback `20240908224959`) | 2013 thread; fetched 2026-12-07 | 90% failure rate; source material; structure; key/tempo not the blocker; gain staging |
| S2 | Sound On Sound, "Bootleg Mixing: Richard X & Mark Vidler" | https://www.soundonsound.com/people/bootleg-mixing-richard-x-mark-vidler | December 2004 | Richard X on tired 4/4 loops; Vidler on beat-mapping the vocal, one-semitone shifts, theory over brute force |
| S3 | Liam McGranahan, "Bastards and Booties: Production, Copyright, and the Mashup Community", *TRANS* 14 | https://www.sibetrans.com/trans/articulo/13/bastards-and-booties-production-copyright-and-the-mashup-community | 2010 (interviews 2008–09) | dj BC, Earworm, Adrian & Mysterious D interviews; GYBO Feb 2002; Bootie Aug 2003; Bastard 2000; OED 2000; Soulwax clearance numbers |
| S4 | Beatles Songwriting Academy, "Meet The Beastles — DJ BC Interview" | https://beatlessongwriting.blogspot.com/2013/09/meet-beastles-dj-bc-interview.html | 2013-09-09 | key/tempo insufficient; megamix vs mashup; 1995 4-track start |
| S5 | Pitchfork, "Girl Talk" interview | https://pitchfork.com/features/interview/6415-girl-talk/ | 2006-08-29 | not a mashup fan; recontextualisation; pop enthusiast; glass-manufacturer clearance friction |
| S6 | F Newsmagazine, "Still Not a DJ: an Interview with Sound Artist Girl Talk" | https://www.fnewsmagazine.com/2007-feb/still-not-a-dj.php | 2007-02 | sample catalog method; Oswald/plunderphonics lineage |
| S7 | Billboard, "Girl Talk on How He Avoided Getting Sued for Sampling" | https://www.billboard.com/music/music-news/girl-talk-interview-2020-9367418/ | 2020-04-29 | fair use; sample-based beats; *All Day* 2010 |
| S8 | TIME, "Viral Mashup Master DJ Earworm…" | https://time.com/5744215/dj-earworm-2019-interview/ | 2019-12-12 | strictly numeric selection; everyone-knows constraint; tempo slowdown; AI stem extraction |
| S9 | Vox, "The decade in pop music, explained by mashup artist DJ Earworm" | https://www.vox.com/2015/12/23/10658390/dj-earworm-united-state-of-pop-2015-mashup-interview | 2015-12-23 | out-of-key as early shortcut; rock hard to mash; 2007–09 BPM range |
| S10 | Party Ben, downloads page (his own track notes) | http://www.partyben.com/downloads/ | undated; retrieved 2026-12-08 | bed chosen for rhythm; 10 months to spot a key match; no-acapella edits; cliché self-awareness; set-level dynamics |
| S11 | Red Bull Music Academy Daily, "Coldcut: Back to the Future" | https://daily.redbullmusicacademy.com/2018/01/coldcut-dj-history-interview/ | 2018-01 (interview conducted 1999) | Lessons as the model; lazy acapella; DJ as collagist; cheap DIY technology |
| S12 | Double Dee, "Making The Lessons — Tech Notes" | https://ddski.com/double-dee-making-the-lessons | undated | tape-editing workflow; punch-in looping; constraint forces decisions |
| S13 | John Oswald, "Plunderphonics, or Audio Piracy as a Compositional Prerogative" | https://econtact.ca/16_4/oswald_plunderphonics.html | essay 1985 | recognition as the commodity; acknowledgement vs fences |
| S14 | Wired, "The Man Who Stole Michael Jackson's Face" | https://www.wired.com/1995/02/oswald/ | 1995-02 | 78 rpm as an analytical lens; settlement and destruction of CDs |
| S15 | Wired, "The Letter U and the Numeral 2" | https://www.wired.com/1995/01/negativland/ | 1995-01 | Negativland/U2 facts; "Art, they are fond of reminding us, is not a business" |
| S16 | The Vinyl Factory, "Since I Left You: How The Avalanches weaved thousands of samples…" | https://www.thevinylfactory.com/features/the-avalanches-since-i-left-you | 2016-06-02 | 3,500 samples folklore; Chater on finding a corner rather than competing |
| S17 | Electronic Sound, "Fred Deakin 'The Staunton Lick'" | https://www.electronicsound.co.uk/features/landmarks/fred-deakin/ | 2023-02-09 | 50p records; spoken sample as concept; tempo changes as form |
| S18 | Lángoló, "It's Easy, When You See a Path Already Opened — Marc Collin of Nouvelle Vague" | https://langolo.hu/its-easy-when-you-see-a-path-already-opened-an-interview-with-marc-collin-of-nouvelle-vague/ | 2026-05-19 | Tainted Love origin; direction-confusion; audience not knowing the originals |
| S19 | Songfacts, "John Wheeler of Hayseed Dixie" | https://www.songfacts.com/blog/interviews/john-wheeler-of-hayseed-dixie | 2013-01-15 | Eton Rifles frame reversal; not-deep register; AC/DC as template |
| S20 | Electronic Beats, "Germans are probably funny people: An interview with Uwe Schmidt" | https://www.electronicbeats.net/interview-with-uwe-schmidt | 2013-04-11 | the joke needs the listener's cultural frame |
| S21 | Perfect Sound Forever, Christian Marclay interview | https://www.furious.com/perfect/christianmarclay.html | undated | records as instruments; studio as instrument |
| S22 | Delia Derbyshire interview (delia-derbyshire.net) | https://delia-derbyshire.net/sites/interview_surface.php.html | undated | tape loops; the discipline of number |
| S23 | William S. Burroughs, "The Cut-Up Method of Brion Gysin" (UbuWeb text) | https://www.robertspahr.com/teaching/map2/cutup_gysin_burrough.pdf | undated text; describes summer 1959 | cut-up as method; "cut-ups are for everyone" |
| S24 | ISM, "Origins of sampling and musique concrète" | https://www.ism.org/news/origins-of-sampling-and-musique-concrete/ | 2026 | Schaeffer 1948; looping/reversing/splicing |
| S25 | Fact, "A beginner's guide to King Tubby" | https://www.factmag.com/2015/05/19/king-tubby-beginners-guide-dub-reggae/ | 2015-05-19 | version B-sides; 1971 MCI desk; dub as remix |
| S26 | Fact, "A Beginner's Guide to Tom Moulton…" | https://www.factmag.com/2013/05/10/a-beginners-guide-to-tom-moulton-inventor-of-the-remix-and-the-12-single/ | 2013-05-10 | 1973 edit; 1974 12-inch; first disco break |
| S27 | BBC News, "Amen Break musician finally gets paid" | https://www.bbc.com/news/entertainment-arts-34785551 | 2015-11-11 | 1969 track; six-second break; 2015 payout |
| S28 | Ethan Hein, "The Amen Break" | https://www.ethanhein.com/wp/2011/the-amen-break/ | 2011-09-09 | Coleman; most-sampled recording; no royalties |
| S29 | Creative Commons, "ccMixter: A Collaborative Music Community" | https://creativecommons.org/2023/06/27/ccmixter/ | 2023-06-28 | ccMixter 2004 |
| S30 | Detroit Metro Times, "E=MC Honky" | https://www.metrotimes.com/music-2/emc-honky-2176644/ | 2003-07-23 | MC Honky persona; whole-tape access vs three-second sample |
| S31 | Some Assembly Required interview index | https://www.awphooey.com/sar-interview | undated; interviews 2002–2007 | scene roster and interview dates: Tape-beatles, People Like Us, ECC, Freelance Hellraiser, Vidler, Girl Talk |
| S32 | Wikipedia, "Go Home Productions" | https://en.wikipedia.org/wiki/Go_Home_Productions | n/a | XFM *The Remix*; 2003 Superchunk; Ray of Gob |
| S33 | Wikipedia, "Double Dee and Steinski" | https://en.wikipedia.org/wiki/Double_Dee_and_Steinski | n/a | Lesson years |
| S34 | Wikipedia, "Doctor Who theme music" | https://en.wikipedia.org/wiki/Doctor_Who_theme_music | n/a | 1963, Grainer/Derbyshire |
| S35 | plunderphonics.com, discography | http://www.plunderphonics.com/xhtml/xdiscography.html | n/a | *Plunderphonic* CD 1989, "not for sale" |
| S36 | PopMatters, "The Gourds: Heavy Ornamentals" | https://www.popmatters.com/the_gourds_heavy_ornamentals-2495675396.html | 2006-02-24 | "Gin and Juice" 1998 |
| S37 | The New York Times, "Is It Fusion? To Say the Least" | https://www.nytimes.com/library/music/070600coconut-music.html | 2000-07-06 | Señor Coconut around 2000 |
| S38 | Jordan Roseman (DJ Earworm), *Audio Mashup Construction Kit* | cited via S3 | 2007 | the scene's own how-to; "more direct and honest" |
| S39 | Tape Op #159, "Kid Koala: Turntablism Meets Studio Innovation" | https://tapeop.com/interviews/159/kid-koala | undated | turntable as chameleon instrument; Muppet Show DNA |
| S40 | Wikipedia, "dj BC" | https://en.wikipedia.org/wiki/DJ_BC | n/a | *The Beastles* 2004 |
| S41 | Kembrew McLeod, *Owning Culture* (2001), *Freedom of Expression* (2005), *Creative License* (2011, with Peter DiCola) | cited via S3 for the "modernist collage aesthetic" line (McLeod 2005:81) | 2001/2005/2011 | the legal-scholarship frame; sampling as culture, not theft |

**Thin trails, named:**

- **Party Ben's method** is documented only in his own track notes [S10]; I found no interview in
  which he describes technique at length. The notes are primary but fragmentary.
- **Richard Cheese** — his site's FAQ and bio are about the act, not the method; no craft interview
  was located this session. He is in the collection (21 plays) and in the lineage as a
  recontextualiser, but nothing here rests on a claim about his method.
- **DJ Food / Strictly Kev** — 57 plays, and he writes prolifically, but I did not find a post in
  which he describes mashup method. The Coldcut interview [S11] covers the Solid Steel/Ninja Tune
  lineage he belongs to.
- **MC Honky** — the only source found is a 2003 local-press piece [S30] in which Mark Oliver
  Everett describes the persona, not the method. The persona's claim (whole master tapes rather
  than three-second samples) is a joke about craft, and I have treated it as a joke.
- **The 1990 Oswald seizure** — the settlement is documented in his own words [S14], but I did not
  find a dated court record this session, so the document does not assert a year for it.
- **"As Heard on Radio Soulwax" folklore** — the common story that it was pulled for uncleared
  samples is not what the sources say. It was cleared at enormous cost and still blocked in the US
  [S3]. The correction is in §1.2.
