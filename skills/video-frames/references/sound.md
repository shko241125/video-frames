# Sound: who speaks, and what is not speech

Both need the sound in the bundle (`SOUND` in the plan). `pip install sherpa-onnx` in your own sandbox;
on the user's computer ask first. The models come from huggingface.co once (34 MB for
speakers, 6 MB for sounds) and need no account. If they cannot be fetched, say so and go on
without; do not look for them elsewhere.

## Who said what

For interviews, debates, panels, lectures with questions. Not for one speaker.

1. **Count the people who speak** from the sheets: faces, name plates, "my guest today". The
   count is the most useful thing you can give it. Count everyone who says more than a
   sentence; a host who only says "thank you" is corrected afterwards (step 4).
2. Transcribe first, then:

   ```
   python3 -I scripts/vf_sound.py speakers <dir> --count 3
   ```

   It takes a fifth of the video's length or less, so run it in the background for anything long.
   Without `--count` it guesses, and it often finds one or two voices too many.
   **Check the shares it prints** against what you saw. Two people with similar voices can end up as one
   letter while a few seconds of noise take the free place. The sign is a voice with next to no
   speech, someone you saw talk without a letter, or the line `SOUNDS LIKE TWO PEOPLE` (in a test it named all 10
   letters that held two people, and 4 of 55 that held one: check the screen at the times it gives). Then run it again
   with one more, and give the extra letter the name of the person it belongs to.
3. **Match letters to people.** View the sheet it makes: the screen while each voice speaks
   alone. The camera may show the listener, so use at least two signs: the sheet and the words
   ("I'm Anne McNeil", being addressed by name, who asks and who answers). Then:

   ```
   python3 -I scripts/vf_sound.py speakers <dir> --name A="Anne McNeil" --name B="진행자"
   ```

   Leave a voice unnamed when you cannot tell: "voice C" is a fine name. Never name someone from how the
   voice sounds, and do not infer sex, age or origin from it.

   When the sheet does not settle it, look at who holds the microphone or moves the lips around a change of
   speaker; `--box` enlarges a small camera picture in the corner of slides:

   ```
   python3 -I scripts/vf_bundle.py strip <dir> 7:00 7:12 --box 0.8,0,1,0.22
   ```
4. **Correct what you can see is wrong**, a new letter for a new person, `-` for nobody (laughter):

   ```
   python3 -I scripts/vf_sound.py speakers <dir> --set 12:44-12:46=E --name E="사회자"
   ```
5. `vf_sound.py dialogue <dir> [START END] --sounds` prints the conversation, with applause, laughter and
   the gaps in which nothing was transcribed. Build "who claimed what" from it, with times.
   **Questions from the audience are often in those gaps**, spoken without a microphone. Say that
   the question cannot be heard; if you infer it from the answer, call it a guess.

What to expect, measured on nine clips of real talk shows, news and debates it was not
adjusted to (VoxConverse, 2 to 6 speakers): with `--count`, 5% of the speech went to the wrong
person on average, from 0% to 16% by clip; without it 9%, and the number of voices was right in
only 3 of 9. In four transcribed clips the right person got 78%, 89%, 99.7% and 100% of the
words. In real Korean: 1% in a studio debate of three, 0% to 5% in four phone calls, 12% in a call between two
people of the same age and sex, 10% in a lively show of three women with music under it. Similar voices are the hard case: there,
check every short line (a question, "아, 네") against the screen.

- Short interjections, people talking over each other, and the word or two around a change
  of speaker go wrong most. Before you attribute a claim that matters, read the lines around it: does it
  fit what this person argues? Look at the frame, and say when it is uncertain.
- One person can become two letters (a phone line, a clip played in the show): give both the same name.
- With loud noise under the speech, or singing, whole stretches can go unheard (half of the speech in
  one of the nine clips). `speakers` then says how many words lie where no voice was found, and
  `dialogue` gives them to "voice ?". Do not guess whose they are from the letters around.
- Music and laughter can be taken for a voice.

## The sound as a picture

```
python3 -I scripts/vf_sound.py picture <dir> [2:30 9:00]
```

draws, row by row under the pictures of the same moments: a spectrogram, the loudness, coloured
marks for music, applause, laughter, other sounds and near silence, and a line per speaker when
`speakers` was run. View it, and send it if the user likes to see it.

Use it to find where a talk ends and questions begin (applause), the intro music, a demo sound, a long pause, where to cut. How to read the spectrogram: speech is
a stack of short wavy stripes with gaps; music holds steady level lines or a regular beat;
applause and noise fill the whole height evenly; silence is white. Faint stripes in a stretch marked nearly silent are
often someone without a microphone.

In a test with sounds put into speech it found 18 of 20 pieces of music, also quiet ones under a voice, 12 of 12 bursts of applause and 11 of 12 of laughter,
with a false mark every few minutes. The names under OTHER SOUND are often wrong ("chopping", "spray"): say "a sound",
or what the picture shows was happening. It cannot tell you which song it is, what mood it has, or how
anyone feels, so do not write that.
`--no-tags` draws it without any model; then only loudness and silence are measured.
