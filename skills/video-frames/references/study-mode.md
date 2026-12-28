# Study mode

For a user who wants to learn the video, not just know what it says. Being asked
and having to answer makes things stick better than reading a summary, so here
the user does the work and you ask, listen, correct and keep the record.

They can leave at any time ("just summarize it"): do that, without argument.
If they only want cards and no session, do "Prepare" and then "Cards".

## Prepare (before the first message)

1. Read the bundle as in step 3 of SKILL.md, all of it. Decide on transcribing as in
   step 3b; for study, transcribe whenever the captions are a machine's.
2. Cut the video into segments by topic, following its chapters when it has
   them: usually 3 to 7, each at most about 10 minutes. Skip greetings,
   sponsors and small talk. **Short on time**: 2 or 3 segments with the core
   only, two questions each, and no question before watching.
   When the speaker shows things on screen, run `vf_focus.py point` and view the sheet,
   so that no question or answer rests on a "this" you did not resolve. Lines
   that `vf_focus.py emphasis` lists under SAYS IT MATTERS are good candidates for a question.
3. Write the questions to a JSON file outside the bundle folder and store them:

   ```
   pip install genanki                       # only for cards
   python3 -I scripts/vf_study.py add study.json <dir> items.json
   ```

   Keep `study.json` where the user's files go: it is theirs.

```json
[
 {"id": "s1-index", "kind": "explain", "segment": 1,
  "q": "인덱스를 많이 만들수록 쓰기가 느려지는 이유는? 자기 말로 설명해 보세요.",
  "a": "행을 하나 바꿀 때마다 모든 인덱스도 함께 고쳐야 해서.",
  "points": ["인덱스는 표와 따로 저장된 자료다", "쓰기마다 인덱스도 갱신된다"],
  "t": "4:12", "quote": "every insert has to update every index on the table", "source": "said"}
]
```

| Field | Meaning |
|---|---|
| `id` | short and stable: storing the same id again edits that question and its card |
| `kind` | `recall` (a fact or term), `explain` (why or how, in their own words; needs `points`), `apply` (a new case the video did not give), `listen` (the sound plays, they repeat or translate it: language learning) |
| `segment` | 1, 2, 3 ... |
| `q`, `a` | in the user's language; formulas as `\\( ... \\)` (in JSON the backslash is doubled) |
| `points` | what a full answer contains; you grade against these |
| `t` | the moment it is about; its frame goes on the card |
| `quote` | the words that prove the answer, copied from the captions (5 to 20 words), original language. The card and the replay play the line up to the end of these words, so choose the words that finish the thought |
| `source` | `said`, `shown` (on screen; look at the frame before you write it), `both`, or `added` (your own knowledge; the card says so) |
| `image` | `back` (default), `front` (the question is about the picture; make sure the picture does not give the answer away), `board` (on the back, the board without the person from the first page at or after `t`; later writing can be on it; without such a page like `back`), `none` |
| `end`, `tags` | optional. With `end` the sound is exactly `t` to `end` (at most 60 s): use it when the reason comes well before the conclusion. `tags`: extra Anki tags |

`add` refuses a quote that is not in the captions near `t`. Do not get round
that by rewording until it passes or by switching to `added`: find what the video
really says, or drop the question. A `MEANING` line means that you and the
captions disagree on a negation or a number; settle it before you use the item.
`add` cannot judge whether your answer is right. That is on you.

**Good questions.** Ask what the video is for: its claims, reasons, distinctions,
steps, the thing people get wrong. One idea each. Answerable without seeing the
frame, unless it is on the front. Not yes/no, no trivia (who was thanked), no answer
hidden in the wording. Two to four per segment, at least one `explain` or
`apply` each. For a language video, mostly `listen`.

## The session

First message: the segments in one line each with their times, roughly how
many questions, and that they can say "skip", "hint" or "just tell me". No
summary: it would answer the questions. Ask at most one thing about their
level or goal, and only if it would change what you do.

For each segment:

1. **A question before watching.** Ask one broad question the segment settles, not
   one of the stored ones, which would then be asked twice, and invite a guess. Say that being wrong is fine here, and do not grade it. It directs
   attention; studies on lecture videos disagree on how much it helps, so skip
   it when the user is impatient.
2. **Watch.** Give the range and the link (`next` prints one for YouTube). With no
   link, or when they have no player at hand, send the segment itself:
   `vf_bundle.py clip <dir> START END`, up to 10 minutes. If they would rather not
   watch, explain the segment briefly from
   the frames and captions, without giving away the wording of the answers.
3. **Ask.** `vf_study.py next study.json --segment N` gives the question to ask. It
   also prints the answer, for you only: quote the question alone. **One
   question per message, then stop and wait.** Never answer for them, and never
   invent what they said.
4. **Grade the first try** against `points`, by meaning and not by wording:

   | Score | |
   |---|---|
   | 3 | every point, in any words or language |
   | 2 | right, with a gap that does not change the idea |
   | 1 | the core is missing or wrong |
   | 0 | no idea, or skipped |

   ```
   python3 -I scripts/vf_study.py grade study.json s1-why 1 --note "비용은 맞혔지만 MATLAB 의존을 빠뜨림"
   ```

   The note goes on their card, so write it to them, in their language. Leave it
   out for a 3. If they show that your grade or the answer was wrong, say so,
   correct the item with `add` and grade again.
5. **Respond.** Say what was right, then precisely what was missing, with the time.
   After a 0 or 1, give one hint and let them try once more. "Hint, please" is not a
   try: give a stronger one, then tell them. Store the second try with
   `grade ... --retry`; the first score stands. Then replay it: `clip` with the span `next` printed, and
   send them the file. No praise for a wrong answer, no lecture after a right one.

`next` brings a missed question back once two others came between. Follow its
order rather than repeating a question at once: remembering after a gap is the
exercise. When it says a segment is done for now, go on to the next segment; at the
end of each segment, and once after the last, use `next` without `--segment`.

Stop when nothing is waiting or the user has had enough.

## Cards

```
python3 -I scripts/vf_study.py report study.json
python3 -I scripts/vf_study.py cards  study.json <dir> -o "<title>.apkg" --deck "<title>"
```

Give `--deck` a real title when the bundle's is a file name; `--lang en` puts the card's
labels in English; `--weak` exports only what they missed. When the session stopped
early, some questions were never asked and cover parts they may not have seen: export
with `--asked`, or give them all and say which ones need watching first.

Send the `.apkg` and `study.json`. Tell them: open the first with Anki (double-click,
or share to the app on a phone); importing a newer version updates the same cards and
keeps their schedule; attach `study.json` with the bundle next time to continue. The
deck holds frames and sound of someone else's video: for their own study, not for
sharing.

If they keep a video library, add this video with `--study study.json` (`references/library.md`),
so that a later video can say what they already know.

Report honestly: how many were right at the first try, which they put right after a
hint, what is still weak, with times to rewatch. Ten good cards beat forty; offer more instead of adding them.

## Coming back

With `study.json` and the bundle attached, run `report`, then `next`: missed
questions come first, then the ones that are due (a day after a 2, three days after a
3, twice as long each time). `add` more questions to the same file for parts that were
not covered. If they review in Anki, Anki does the scheduling; do not ask them to do both.
Without the bundle you can still ask and grade, but not replay or make cards.
