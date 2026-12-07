# The music studio

This document says what the music studio does and what is still to come.
The studio is the delivery; the wish it answers was an open-source music
player that combines playback, DJ-style audio control, source separation and
music learning.

The studio lives in the player screen of the YouTube application
(`com.vydrill.youtube`).  The source is shared with the desktop
application, but the studio is only shown when the interface is built for
the YouTube player, so the full application is untouched for now.

## Where it is

    apps/desktop/frontend/src/features/music/
        dsp/fft.ts          the transform, the window and the spectrum
        dsp/pitch.ts        the notes: YIN, and a quick spectral detector
        dsp/tempo.ts        the onsets, the tempo and the beat grid
        dsp/chroma.ts       the twelve pitch classes, the key, the chords
        dsp/eq.ts           the equaliser and the filters
        dsp/timeStretch.ts  the tempo and the pitch
        dsp/stems.ts        the four families of sound and their mixer
        analysis.ts         everything the engine knows about a recording
        engine.ts           the mixer the player is heard through
        metronome.ts        the click of the rhythm training
        microphone.ts       the voice of the vocal practice
        practice.ts         the exercises of the ear training
        MusicStudio.tsx     the screen itself

## What it does

### The deck

The controls a DJ turns while a record is playing.

| Control | What it does | Where it works |
|---|---|---|
| Playback speed | 0.5× to 10×, the speed of the media itself | The player |
| Key lock (master tempo) | The tempo changes and the pitch stays | The player (`preservesPitch`) |
| Beat sync | Puts the tempo on a chosen number of beats a minute | The player, once the track has been read |
| Loop | A part of the recording repeats, from the place you chose to the place you chose | The player |
| Cue points | Three places the recording can be come back to | The player |
| Crossfade | The sound is brought down as the track runs out | The player |
| Equaliser | Low, middle and high, twelve decibels each way | The mixer |
| Filters | A low-pass and a high-pass | The mixer |
| Master | The level of the whole output | The mixer |

### The studio

The recording is fetched from the bridge, decoded, and read.

* **The waveform** — the shape of the recording, drawn with the place the
  playback is at; clicking it moves the playback.
* **The tempo** — the beats a minute, and the beat grid.
* **The key** — the tonic and whether it is the major or the minor one,
  with the other keys that fit almost as well.
* **The chords** — the chord that is playing, and when it changes.
* **The melody** — the notes that are sung, with the frequency, the MIDI
  number and how far each note is from the note beside it.
* **The four families** — the voice, the drums, the bass and the other
  instruments, each on its own fader, with mute and solo.
* **The tempo and the pitch of the studio** — the recording is stretched
  and transposed before it is played.

### The practice

* **Ear training** — an interval or a chord is played, and the listener
  says which one it was.  The score is kept.
* **Rhythm training** — a metronome at any tempo, and a pattern of
  sixteenth notes to clap along with.
* **Vocal practice** — the microphone is opened, the note that is sung is
  read out of it, and it is compared with the note of the melody.

## How the parts work

### The tempo without the pitch

The browser's own media element changes its speed with
`playbackRate`.  When the key lock is on, the element is told to keep the
pitch (`preservesPitch`), and the music moves without changing its key.
This is the same thing a DJ's master tempo does, and it costs nothing.

### The pitch without the tempo

The studio changes the pitch itself.  The recording is played faster —
which raises the sound — and the result is then stretched back to its
original length by a phase vocoder, which keeps the sound where it was.

The planning document suggests a library such as Rubber Band or
SoundTouch for the stretch.  The application ships without native
libraries, so the phase vocoder is written out here
(`dsp/timeStretch.ts`); it can be replaced by a library later without
changing anything above it.

### The four families of sound

The original plan called for a neural separator such as Demucs.  Such a
model is far too large to ship inside an APK, and the application has to work
without a download, so the separation is built from the shape of the sound:

* the **bass** is what is left below 180 Hz,
* the **vocals** are the middle of the stereo picture between 200 Hz and
  4 kHz, where a voice sits,
* the **drums** are the high, sharp sounds above 3.5 kHz together with
  what the two channels disagree about, and
* the **other** part is whatever is left over.

It is an estimate and not a studio separation: the families overlap, so a
stem that is raised also raises what it contains of the others.  The
architecture is the one the planning document describes, so a real
separator can be put in its place later.

### The notes

Two detectors are used.  The YIN detector is the careful one: it is slow,
and it is used where one note has to be read exactly right.  The spectral
detector reads the note out of the autocorrelation of the frame, which is
worked out with a transform, and it is fast enough to be run over a whole
recording.

## What is still to come

* A neural separator, when a model small enough to ship exists.
* Several decks that can be mixed against each other, rather than the one
  deck of the studio.
* The voice of the learner compared with the melody note by note, rather
  than only at the moment.
* The analysis carried out by the engine, so that it can be carried out
  while the track plays instead of after it has been read.

## The parts of the plan that are not here

* **Instrumental generation.** The plan asks the player to make an
  instrumental out of a song.  The separation here takes the song apart; it
  does not make a new recording out of the pieces.
* **A queue and a playlist.** The plan lists them among the parts of the
  playback engine.  They belong to the full application, and the
  YouTube player was asked to carry four screens only — the player, the
  settings, the diagnostics and the terms — so the queue and the playlist
  are not part of it.  The loop of the deck covers the repeating of a part
  of the track.
* **A real separation model.** See above: the families of sound are an
  estimate, and the model that would make them true cannot be shipped
  inside an APK.
