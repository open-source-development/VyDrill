/**
 * The music studio of the player.
 *
 * This is the part of the application that the planning document asks for:
 * the DJ controls, the analysis of the music and the practice modes.  It is
 * shown inside the player, because the music it works on is the music that
 * is playing.
 *
 * The three sections are:
 *
 * * the **deck** — the controls a DJ turns while a record is playing: the
 *   tempo, the key lock, the beat sync, the loop, the cue points, the
 *   crossfade, the equaliser and the filters;
 * * the **studio** — the recording itself, read into the engine: its
 *   waveform, its tempo, its key, its chords, its melody, and the four
 *   families of sound it is made of, each on its own fader; and
 * * the **practice** — the ear training, the rhythm training and the vocal
 *   practice.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AudioLines,
  Disc3,
  GraduationCap,
  Loader2,
  Music2,
  Play,
  Pause,
  Repeat,
  Square,
  Timer,
  Waves,
} from "lucide-react";

import { Alert, Badge, Button, Card, CardBody, CardHeader, Label, Select, cn } from "@/components/ui";
import { analyseTrack, noteAt, type TrackAnalysis } from "./analysis";
import { EQ_BANDS, type EqBand } from "./dsp/eq";
import type { DetectedPitch } from "./dsp/pitch";
import { STEM_LABELS, STEM_NAMES, type StemName } from "./dsp/stems";
import { MusicEngine, type CuePoint } from "./engine";
import { Metronome } from "./metronome";
import { MicrophonePitch } from "./microphone";
import {
  buildRhythmPattern,
  comparePitch,
  EarTrainer,
  frequencyFor,
  type IntervalExercise,
  type PitchComparison,
} from "./practice";

/** What the studio can be asked to show. */
export type StudioTab = "deck" | "studio" | "practice";

/** What the studio needs to know about the player. */
export interface MusicStudioProps {
  /** Where the player is, in seconds. */
  position: number;
  /** Move the player to another place. */
  onSeek: (time: number) => void;
  /** The media element of the player, when there is one. */
  getMediaElement: () => HTMLMediaElement | null;
  /** The speed the player is running at. */
  rate: number;
  /** Change the speed of the player. */
  onRateChange: (rate: number) => void;
  /** Whether the player is playing. */
  playing: boolean;
  /** The URL of the audio-only session, which the studio reads. */
  studioUrl: string | null;
}

/** The cue points the deck keeps. */
const CUE_LABELS = ["A", "B", "C"];

/** How long the crossfade takes at most, in seconds. */
const MAX_CROSSFADE_SECONDS = 10;

export function MusicStudio({
  position,
  onSeek,
  getMediaElement,
  rate,
  onRateChange,
  playing,
  studioUrl,
}: MusicStudioProps) {
  const [tab, setTab] = useState<StudioTab>("deck");
  const engineRef = useRef<MusicEngine | null>(null);
  const metronomeRef = useRef<Metronome | null>(null);
  const trainerRef = useRef<EarTrainer | null>(null);
  const microphoneRef = useRef<MicrophonePitch | null>(null);

  if (!engineRef.current) engineRef.current = new MusicEngine();
  if (!metronomeRef.current) metronomeRef.current = new Metronome();
  if (!trainerRef.current) trainerRef.current = new EarTrainer();
  if (!microphoneRef.current) microphoneRef.current = new MicrophonePitch();

  // -- The deck --------------------------------------------------------------

  const [keyLock, setKeyLock] = useState(false);
  const [mixerAttached, setMixerAttached] = useState(false);
  const [equalizer, setEqualizer] = useState<Record<EqBand, number>>({ low: 0, mid: 0, high: 0 });
  const [lowpass, setLowpass] = useState<number | null>(null);
  const [highpass, setHighpass] = useState<number | null>(null);
  const [master, setMaster] = useState(1);
  const [loop, setLoop] = useState<{ start: number; end: number } | null>(null);
  const [cues, setCues] = useState<CuePoint[]>([]);
  const [crossfade, setCrossfade] = useState(0);
  const [targetBpm, setTargetBpm] = useState(120);

  // -- The studio ------------------------------------------------------------

  const [studioState, setStudioState] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [studioMessage, setStudioMessage] = useState<string | null>(null);
  const [analysis, setAnalysis] = useState<TrackAnalysis | null>(null);
  const [studioPosition, setStudioPosition] = useState(0);
  const [studioPlaying, setStudioPlaying] = useState(false);
  const [studioTempo, setStudioTempo] = useState(1);
  const [studioPitch, setStudioPitch] = useState(0);
  const [studioBusy, setStudioBusy] = useState(false);
  const [stemLevels, setStemLevels] = useState<Record<StemName, number>>({
    vocals: 1,
    drums: 1,
    bass: 1,
    other: 1,
  });
  const [stemMutes, setStemMutes] = useState<Record<StemName, boolean>>({
    vocals: false,
    drums: false,
    bass: false,
    other: false,
  });
  const [stemSolos, setStemSolos] = useState<Record<StemName, boolean>>({
    vocals: false,
    drums: false,
    bass: false,
    other: false,
  });

  // -- The practice ----------------------------------------------------------

  const [exercise, setExercise] = useState<IntervalExercise | null>(null);
  const [answer, setAnswer] = useState<string | null>(null);
  const [score, setScore] = useState({ answered: 0, correct: 0 });
  const [metronomeOn, setMetronomeOn] = useState(false);
  const [metronomeTempo, setMetronomeTempo] = useState(120);
  const [rhythm, setRhythm] = useState(() => buildRhythmPattern());
  const [microphoneState, setMicrophoneState] = useState<
    "idle" | "asking" | "listening" | "unavailable"
  >("idle");
  const [sungNote, setSungNote] = useState<{
    note: string;
    frequency: number;
    midi: number;
    cents: number;
    clarity: number;
  } | null>(null);

  const engine = engineRef.current;
  const metronome = metronomeRef.current;
  const trainer = trainerRef.current;

  // The key lock keeps the pitch of the music while the tempo changes.
  useEffect(() => {
    const element = getMediaElement();
    if (!element) return;
    const withProperty = element as HTMLMediaElement & {
      webkitPreservesPitch?: boolean;
      mozPreservesPitch?: boolean;
    };
    withProperty.preservesPitch = keyLock;
    withProperty.webkitPreservesPitch = keyLock;
    withProperty.mozPreservesPitch = keyLock;
  }, [getMediaElement, keyLock]);

  // The mixer is attached to the player only when the user asks for it.
  useEffect(() => {
    const element = getMediaElement();
    if (!element) {
      setMixerAttached(false);
      return;
    }
    if (mixerAttached) {
      engine.attachElement(element);
    } else {
      engine.detachElement();
    }
    return () => {
      if (!mixerAttached) engine.detachElement();
    };
  }, [engine, getMediaElement, mixerAttached]);

  useEffect(() => {
    engine.setEqualizer(equalizer);
  }, [engine, equalizer]);

  useEffect(() => {
    engine.setFilters({ lowpass, highpass });
  }, [engine, lowpass, highpass]);

  useEffect(() => {
    engine.setMaster(master);
  }, [engine, master]);

  // The loop sends the player back to its beginning when it reaches the end.
  useEffect(() => {
    if (!loop) return;
    if (position >= loop.end) onSeek(loop.start);
  }, [loop, onSeek, position]);

  // The crossfade brings the sound down as the track runs out, and brings
  // it back up when it starts again.
  useEffect(() => {
    const element = getMediaElement();
    if (!element) return;
    if (crossfade <= 0) {
      element.volume = 1;
      return;
    }
    const duration = element.duration;
    if (Number.isFinite(duration) && duration > 0) {
      const remaining = duration - position;
      if (remaining < crossfade && remaining > 0) {
        element.volume = Math.max(0, remaining / crossfade);
        return;
      }
    }
    element.volume = 1;
  }, [crossfade, getMediaElement, playing, position]);

  // The studio tells the interface where the recording is.
  useEffect(() => {
    engine.onChange((at, isPlaying) => {
      setStudioPosition(at);
      setStudioPlaying(isPlaying);
    });
    return () => engine.onChange(null);
  }, [engine]);

  useEffect(() => {
    return () => {
      engine.dispose();
      metronome.dispose();
      microphoneRef.current?.stop();
    };
  }, [engine, metronome]);

  // -- The actions -----------------------------------------------------------

  const loadStudio = useCallback(async () => {
    if (!studioUrl) return;
    setStudioState("loading");
    setStudioMessage("The track is being fetched and read.");
    try {
      const buffer = await engine.loadUrl(studioUrl, { separate: true });
      if (!buffer) throw new Error("The audio could not be decoded.");
      setStudioState("ready");
      setStudioMessage(null);
      setAnalysis(null);
      // The analysis is heavy, so it is carried out after the track is
      // ready and the interface has been drawn.
      window.setTimeout(() => {
        try {
          setAnalysis(analyseTrack(buffer));
        } catch {
          setStudioMessage("The track plays, but it could not be analysed.");
        }
      }, 50);
    } catch (error) {
      setStudioState("error");
      setStudioMessage(
        error instanceof Error ? error.message : "The track could not be read.",
      );
    }
  }, [engine, studioUrl]);

  const toggleStudioPlayback = useCallback(async () => {
    if (studioPlaying) {
      engine.pause();
      return;
    }
    // The studio plays the track itself, so the player is paused: two
    // recordings at once would only make a mess of the beat.
    const element = getMediaElement();
    if (element && !element.paused) element.pause();
    await engine.play();
  }, [engine, getMediaElement, studioPlaying]);

  /**
   * Change the tempo or the pitch of the studio.
   *
   * The recording has to be stretched and transposed before it is played,
   * which takes a moment — so the change is made when the slider is let
   * go, and the screen says that the engine is at work.
   */
  const applyStudioChange = useCallback(
    async (tempo: number, pitch: number) => {
      setStudioBusy(true);
      try {
        await engine.setTempo(tempo);
        await engine.setPitch(pitch);
      } finally {
        setStudioBusy(false);
      }
    },
    [engine],
  );

  const setCue = useCallback(
    (label: string) => {
      setCues((current) => [
        ...current.filter((cue) => cue.label !== label),
        { label, time: position },
      ]);
    },
    [position],
  );

  const jumpToCue = useCallback(
    (label: string) => {
      const cue = cues.find((entry) => entry.label === label);
      if (cue) onSeek(cue.time);
    },
    [cues, onSeek],
  );

  /** Put the tempo of the player on the tempo that was asked for. */
  const beatSync = useCallback(() => {
    if (!analysis || analysis.bpm <= 0) return;
    const wanted = targetBpm / analysis.bpm;
    onRateChange(Number((rate * wanted).toFixed(4)));
  }, [analysis, onRateChange, rate, targetBpm]);

  /** Play the two notes of the ear training. */
  const playInterval = useCallback(
    (exerciseToPlay: IntervalExercise) => {
      if (typeof AudioContext === "undefined") return;
      const context = new AudioContext();
      const now = context.currentTime + 0.05;
      const first = context.createOscillator();
      const second = context.createOscillator();
      const envelope = context.createGain();
      envelope.gain.setValueAtTime(0.0001, now);
      envelope.gain.exponentialRampToValueAtTime(0.3, now + 0.02);
      envelope.gain.setValueAtTime(0.3, now + 0.45);
      envelope.gain.exponentialRampToValueAtTime(0.0001, now + 0.55);
      envelope.connect(context.destination);
      first.connect(envelope);
      second.connect(envelope);
      first.frequency.value = frequencyFor(exerciseToPlay.from);
      second.frequency.value = frequencyFor(exerciseToPlay.to);
      first.start(now);
      first.stop(now + 0.6);
      second.start(now + 0.6);
      second.stop(now + 1.2);
      window.setTimeout(() => void context.close(), 1400);
    },
    [],
  );

  const nextExercise = useCallback(() => {
    const next = trainer.intervalExercise;
    setExercise(next);
    setAnswer(null);
    playInterval(next);
  }, [playInterval, trainer]);

  const answerExercise = useCallback(
    (name: string) => {
      if (!exercise) return;
      const right = trainer.answerInterval(name);
      setAnswer(right ? "right" : "wrong");
      setScore(trainer.result);
    },
    [exercise, trainer],
  );

  const toggleMetronome = useCallback(async () => {
    if (metronomeOn) {
      metronome.stop();
      setMetronomeOn(false);
      return;
    }
    metronome.setTempo(metronomeTempo);
    await metronome.start();
    setMetronomeOn(true);
  }, [metronome, metronomeOn, metronomeTempo]);

  /** Open or close the microphone of the vocal practice. */
  const toggleMicrophone = useCallback(async () => {
    const microphone = microphoneRef.current;
    if (!microphone) return;
    if (microphone.listening) {
      microphone.stop();
      setMicrophoneState("idle");
      setSungNote(null);
      return;
    }
    if (!MicrophonePitch.supported) {
      setMicrophoneState("unavailable");
      return;
    }
    setMicrophoneState("asking");
    try {
      await microphone.start((pitch) => {
        setSungNote(pitch ? { ...pitch } : null);
      });
      setMicrophoneState("listening");
    } catch {
      setMicrophoneState("unavailable");
    }
  }, []);

  const changeMetronomeTempo = useCallback(
    (tempo: number) => {
      setMetronomeTempo(tempo);
      metronome.setTempo(tempo);
    },
    [metronome],
  );

  /**
   * Where the music is at the moment.
   *
   * The studio plays the track itself while the player is paused, so the
   * place is taken from the studio when it is playing and from the player
   * otherwise.  The notes and the chords follow the music either way.
   */
  const shownPosition = studioPlaying ? studioPosition : position;

  // The note that is being sung at the moment, when the studio knows it.
  const currentNote = useMemo(() => {
    if (!analysis) return null;
    return noteAt(analysis.notes, shownPosition);
  }, [analysis, shownPosition]);

  const currentChord = useMemo(() => {
    if (!analysis) return null;
    let found = null;
    for (const chord of analysis.chords) {
      if (chord.time > shownPosition) break;
      found = chord;
    }
    return found;
  }, [analysis, shownPosition]);

  const tabs: Array<{ id: StudioTab; label: string; icon: typeof Disc3 }> = [
    { id: "deck", label: "Deck", icon: Disc3 },
    { id: "studio", label: "Studio", icon: Waves },
    { id: "practice", label: "Practice", icon: GraduationCap },
  ];

  return (
    <Card>
      <CardHeader
        title="Music studio"
        description="Turn the track like a DJ, read what it is made of, and practise with it."
        actions={
          <div role="tablist" aria-label="Music studio" className="flex flex-wrap items-center gap-1">
            {tabs.map((entry) => {
              const Icon = entry.icon;
              return (
                <button
                  key={entry.id}
                  type="button"
                  role="tab"
                  aria-selected={tab === entry.id}
                  onClick={() => setTab(entry.id)}
                  className={cn(
                    "inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium transition-colors",
                    tab === entry.id
                      ? "bg-primary text-primary-foreground"
                      : "text-muted hover:bg-surface-sunken hover:text-text",
                  )}
                >
                  <Icon className="size-3.5" aria-hidden />
                  {entry.label}
                </button>
              );
            })}
          </div>
        }
      />
      <CardBody className="space-y-4">
        {tab === "deck" ? (
          <DeckPanel
            keyLock={keyLock}
            setKeyLock={setKeyLock}
            mixerAttached={mixerAttached}
            setMixerAttached={setMixerAttached}
            equalizer={equalizer}
            setEqualizer={setEqualizer}
            lowpass={lowpass}
            setLowpass={setLowpass}
            highpass={highpass}
            setHighpass={setHighpass}
            master={master}
            setMaster={setMaster}
            loop={loop}
            setLoop={setLoop}
            position={position}
            cues={cues}
            setCue={setCue}
            jumpToCue={jumpToCue}
            crossfade={crossfade}
            setCrossfade={setCrossfade}
            targetBpm={targetBpm}
            setTargetBpm={setTargetBpm}
            beatSync={beatSync}
            canSync={Boolean(analysis && analysis.bpm > 0)}
            rate={rate}
            onRateChange={onRateChange}
          />
        ) : null}

        {tab === "studio" ? (
          <StudioPanel
            state={studioState}
            message={studioMessage}
            load={loadStudio}
            hasUrl={Boolean(studioUrl)}
            analysis={analysis}
            position={studioPosition}
            playing={studioPlaying}
            togglePlayback={toggleStudioPlayback}
            tempo={studioTempo}
            setTempo={(value) => {
              setStudioTempo(value);
              void applyStudioChange(value, studioPitch);
            }}
            pitch={studioPitch}
            setPitch={(value) => {
              setStudioPitch(value);
              void applyStudioChange(studioTempo, value);
            }}
            busy={studioBusy}
            stemLevels={stemLevels}
            setStemLevel={(name, value) => {
              setStemLevels((current) => ({ ...current, [name]: value }));
              engine.setStemLevel(name, value);
            }}
            stemMutes={stemMutes}
            setStemMute={(name, value) => {
              setStemMutes((current) => ({ ...current, [name]: value }));
              engine.setStemMute(name, value);
            }}
            stemSolos={stemSolos}
            setStemSolo={(name, value) => {
              setStemSolos((current) => ({ ...current, [name]: value }));
              engine.setStemSolo(name, value);
            }}
            currentNote={currentNote}
            currentChord={currentChord}
            seek={(time) => engine.seek(time)}
          />
        ) : null}

        {tab === "practice" ? (
          <PracticePanel
            exercise={exercise}
            answer={answer}
            score={score}
            start={nextExercise}
            answerExercise={answerExercise}
            metronomeOn={metronomeOn}
            toggleMetronome={toggleMetronome}
            metronomeTempo={metronomeTempo}
            changeMetronomeTempo={changeMetronomeTempo}
            rhythm={rhythm}
            setRhythm={setRhythm}
            currentNote={currentNote}
            sungNote={sungNote}
            microphoneState={microphoneState}
            toggleMicrophone={toggleMicrophone}
            comparePitch={comparePitch}
          />
        ) : null}
      </CardBody>
    </Card>
  );
}

/** The controls a DJ turns while a record is playing. */
function DeckPanel({
  keyLock,
  setKeyLock,
  mixerAttached,
  setMixerAttached,
  equalizer,
  setEqualizer,
  lowpass,
  setLowpass,
  highpass,
  setHighpass,
  master,
  setMaster,
  loop,
  setLoop,
  position,
  cues,
  setCue,
  jumpToCue,
  crossfade,
  setCrossfade,
  targetBpm,
  setTargetBpm,
  beatSync,
  canSync,
  rate,
  onRateChange,
}: {
  keyLock: boolean;
  setKeyLock: (value: boolean) => void;
  mixerAttached: boolean;
  setMixerAttached: (value: boolean) => void;
  equalizer: Record<EqBand, number>;
  setEqualizer: (value: Record<EqBand, number>) => void;
  lowpass: number | null;
  setLowpass: (value: number | null) => void;
  highpass: number | null;
  setHighpass: (value: number | null) => void;
  master: number;
  setMaster: (value: number) => void;
  loop: { start: number; end: number } | null;
  setLoop: (value: { start: number; end: number } | null) => void;
  position: number;
  cues: CuePoint[];
  setCue: (label: string) => void;
  jumpToCue: (label: string) => void;
  crossfade: number;
  setCrossfade: (value: number) => void;
  targetBpm: number;
  setTargetBpm: (value: number) => void;
  beatSync: () => void;
  canSync: boolean;
  rate: number;
  onRateChange: (value: number) => void;
}) {
  /**
   * How far the speed slider reaches.
   *
   * The deck works between half speed and twice the speed, which is what a
   * beat is matched with.  When the player is running faster than that —
   * the YouTube player goes up to ten times — the slider reaches as far as
   * the player does, so that it never shows a speed the player is not at.
   */
  const speedMaximum = Math.max(2, rate);

  return (
    <div className="space-y-5">
      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Tempo</h3>
        <div>
          <Label htmlFor="studio-tempo" hint={`${rate}×`}>
            Playback speed
          </Label>
          <input
            id="studio-tempo"
            type="range"
            min={0.5}
            max={speedMaximum}
            step={0.01}
            value={Math.min(speedMaximum, Math.max(0.5, rate))}
            onChange={(event) => onRateChange(Number(event.target.value))}
            className="w-full accent-[var(--primary)]"
          />
        </div>
        <label className="flex items-center gap-2 text-xs text-text">
          <input
            type="checkbox"
            checked={keyLock}
            onChange={(event) => setKeyLock(event.target.checked)}
            className="size-4 rounded border-border accent-[var(--primary)]"
          />
          Key lock — the tempo changes, the pitch stays
        </label>
        <div className="flex flex-wrap items-end gap-2">
          <div className="w-28">
            <Label htmlFor="studio-target-bpm" hint="BPM">
              Beat sync to
            </Label>
            <input
              id="studio-target-bpm"
              type="number"
              min={40}
              max={240}
              value={targetBpm}
              onChange={(event) => setTargetBpm(Number(event.target.value) || 0)}
              className="h-9 w-full rounded-lg border border-border bg-surface px-3 text-sm text-text"
            />
          </div>
          <Button variant="secondary" size="sm" onClick={beatSync} disabled={!canSync}>
            <Timer className="size-3.5" aria-hidden />
            Match the tempo
          </Button>
          {!canSync ? (
            <span className="text-[11px] text-muted">
              Read the track in the Studio first to know its tempo.
            </span>
          ) : null}
        </div>
      </section>

      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Loop and cues</h3>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setLoop({ start: position, end: loop?.end ?? position + 4 })}
          >
            <Repeat className="size-3.5" aria-hidden />
            Set the loop start
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setLoop({ start: loop?.start ?? Math.max(0, position - 4), end: position })}
          >
            <Repeat className="size-3.5" aria-hidden />
            Set the loop end
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setLoop(null)}>
            <Square className="size-3.5" aria-hidden />
            Clear
          </Button>
        </div>
        {loop ? (
          <p className="text-[11px] text-muted">
            The loop runs from {formatSeconds(loop.start)} to {formatSeconds(loop.end)}.
          </p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          {CUE_LABELS.map((label) => (
            <Button key={label} variant="outline" size="sm" onClick={() => setCue(label)}>
              Set {label}
            </Button>
          ))}
          {cues.map((cue) => (
            <Button
              key={cue.label}
              variant="ghost"
              size="sm"
              onClick={() => jumpToCue(cue.label)}
              title={`Go to ${formatSeconds(cue.time)}`}
            >
              {cue.label} · {formatSeconds(cue.time)}
            </Button>
          ))}
        </div>
      </section>

      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Mixer</h3>
        <label className="flex items-center gap-2 text-xs text-text">
          <input
            type="checkbox"
            checked={mixerAttached}
            onChange={(event) => setMixerAttached(event.target.checked)}
            className="size-4 rounded border-border accent-[var(--primary)]"
          />
          Route the player through the mixer
        </label>
        {(["low", "mid", "high"] as EqBand[]).map((band) => (
          <div key={band}>
            <Label
              htmlFor={`studio-eq-${band}`}
              hint={`${equalizer[band] > 0 ? "+" : ""}${equalizer[band]} dB`}
            >
              {band === "low" ? "Low" : band === "mid" ? "Middle" : "High"} (
              {EQ_BANDS[band].frequency} Hz)
            </Label>
            <input
              id={`studio-eq-${band}`}
              type="range"
              min={-12}
              max={12}
              step={1}
              value={equalizer[band]}
              onChange={(event) =>
                setEqualizer({ ...equalizer, [band]: Number(event.target.value) })
              }
              className="w-full accent-[var(--primary)]"
            />
          </div>
        ))}
        <div>
          <Label htmlFor="studio-lowpass" hint="Hz">
            Low-pass filter
          </Label>
          <Select
            id="studio-lowpass"
            value={lowpass === null ? "off" : String(lowpass)}
            onChange={(event) =>
              setLowpass(event.target.value === "off" ? null : Number(event.target.value))
            }
          >
            <option value="off">Off</option>
            <option value="20000">20 kHz</option>
            <option value="8000">8 kHz</option>
            <option value="4000">4 kHz</option>
            <option value="2000">2 kHz</option>
          </Select>
        </div>
        <div>
          <Label htmlFor="studio-highpass" hint="Hz">
            High-pass filter
          </Label>
          <Select
            id="studio-highpass"
            value={highpass === null ? "off" : String(highpass)}
            onChange={(event) =>
              setHighpass(event.target.value === "off" ? null : Number(event.target.value))
            }
          >
            <option value="off">Off</option>
            <option value="20">20 Hz</option>
            <option value="80">80 Hz</option>
            <option value="200">200 Hz</option>
            <option value="500">500 Hz</option>
          </Select>
        </div>
        <div>
          <Label htmlFor="studio-master" hint={`${Math.round(master * 100)}%`}>
            Master
          </Label>
          <input
            id="studio-master"
            type="range"
            min={0}
            max={1.5}
            step={0.01}
            value={master}
            onChange={(event) => setMaster(Number(event.target.value))}
            className="w-full accent-[var(--primary)]"
          />
        </div>
      </section>

      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Crossfade</h3>
        <div>
          <Label htmlFor="studio-crossfade" hint={`${crossfade} s`}>
            Fade at the end of the track
          </Label>
          <input
            id="studio-crossfade"
            type="range"
            min={0}
            max={MAX_CROSSFADE_SECONDS}
            step={0.5}
            value={crossfade}
            onChange={(event) => setCrossfade(Number(event.target.value))}
            className="w-full accent-[var(--primary)]"
          />
        </div>
      </section>
    </div>
  );
}

/** The recording, read into the engine. */
function StudioPanel({
  state,
  message,
  load,
  hasUrl,
  analysis,
  position,
  playing,
  togglePlayback,
  tempo,
  setTempo,
  pitch,
  setPitch,
  busy,
  stemLevels,
  setStemLevel,
  stemMutes,
  setStemMute,
  stemSolos,
  setStemSolo,
  currentNote,
  currentChord,
  seek,
}: {
  state: "idle" | "loading" | "ready" | "error";
  message: string | null;
  load: () => Promise<void>;
  hasUrl: boolean;
  analysis: TrackAnalysis | null;
  position: number;
  playing: boolean;
  togglePlayback: () => Promise<void>;
  tempo: number;
  setTempo: (value: number) => void;
  pitch: number;
  setPitch: (value: number) => void;
  busy: boolean;
  stemLevels: Record<StemName, number>;
  setStemLevel: (name: StemName, value: number) => void;
  stemMutes: Record<StemName, boolean>;
  setStemMute: (name: StemName, value: boolean) => void;
  stemSolos: Record<StemName, boolean>;
  setStemSolo: (name: StemName, value: boolean) => void;
  currentNote: { time: number; pitch: { note: string; frequency: number; midi: number; cents: number; clarity: number } } | null;
  currentChord: { time: number; chord: string; notes: string[]; confidence: number } | null;
  seek: (time: number) => void;
}) {
  return (
    <div className="space-y-4">
      {state !== "ready" ? (
        <div className="space-y-3">
          <p className="text-xs leading-relaxed text-muted">
            The studio reads the whole track: its shape, its tempo, its key, the chords it
            plays and the four families of sound it is made of.
          </p>
          <Button
            variant="primary"
            size="sm"
            onClick={() => void load()}
            disabled={state === "loading" || !hasUrl}
            icon={state === "loading" ? <Loader2 className="size-3.5 animate-spin" /> : undefined}
          >
            {state === "loading" ? "Reading the track" : "Read the track"}
          </Button>
          {!hasUrl ? (
            <p className="text-[11px] text-muted">
              Start the music first — the studio reads the track that is playing.
            </p>
          ) : null}
          {message ? <Alert tone="info">{message}</Alert> : null}
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="secondary" size="sm" onClick={() => void togglePlayback()}>
              {playing ? <Pause className="size-3.5" aria-hidden /> : <Play className="size-3.5" aria-hidden />}
              {playing ? "Pause" : "Play"}
            </Button>
            <span className="text-xs text-muted">{formatSeconds(position)}</span>
          </div>

          <Waveform
            peaks={analysis?.peaks ?? []}
            position={position}
            duration={analysis?.duration ?? 0}
            onSeek={seek}
          />

          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="secondary">
              <Activity className="size-3" aria-hidden />
              {analysis && analysis.bpm > 0 ? `${Math.round(analysis.bpm)} BPM` : "Tempo unknown"}
            </Badge>
            {analysis?.key ? (
              <Badge tone="secondary">
                <Music2 className="size-3" aria-hidden />
                {analysis.key.tonic} {analysis.key.scale}
              </Badge>
            ) : null}
            {currentChord ? (
              <Badge tone="primary">
                <AudioLines className="size-3" aria-hidden />
                {currentChord.chord}
              </Badge>
            ) : null}
            {currentNote ? (
              <Badge tone="primary">
                {currentNote.pitch.note} · {currentNote.pitch.frequency.toFixed(1)} Hz ·{" "}
                {currentNote.pitch.cents > 0 ? "+" : ""}
                {Math.round(currentNote.pitch.cents)} cents
              </Badge>
            ) : null}
          </div>

          <section className="space-y-3">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Studio controls</h3>
            {busy ? (
              <p className="flex items-center gap-1.5 text-[11px] text-muted">
                <Loader2 className="size-3 animate-spin" aria-hidden />
                The recording is being stretched and transposed.
              </p>
            ) : null}
            <div>
              <Label htmlFor="studio-studio-tempo" hint={`${tempo}×`}>
                Tempo
              </Label>
              <input
                id="studio-studio-tempo"
                type="range"
                min={0.5}
                max={2}
                step={0.01}
                value={tempo}
                onChange={(event) => setTempo(Number(event.target.value))}
                className="w-full accent-[var(--primary)]"
              />
            </div>
            <div>
              <Label htmlFor="studio-studio-pitch" hint={`${pitch > 0 ? "+" : ""}${pitch} semitones`}>
                Pitch
              </Label>
              <input
                id="studio-studio-pitch"
                type="range"
                min={-12}
                max={12}
                step={1}
                value={pitch}
                onChange={(event) => setPitch(Number(event.target.value))}
                className="w-full accent-[var(--primary)]"
              />
            </div>
          </section>

          <section className="space-y-3">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">The four families</h3>
            {STEM_NAMES.map((name) => (
              <div key={name} className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-text">{STEM_LABELS[name]}</span>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      aria-pressed={stemMutes[name]}
                      onClick={() => setStemMute(name, !stemMutes[name])}
                      className={cn(
                        "h-6 rounded px-1.5 text-[10px] font-semibold uppercase",
                        stemMutes[name]
                          ? "bg-error text-white"
                          : "bg-surface-sunken text-muted hover:text-text",
                      )}
                    >
                      Mute
                    </button>
                    <button
                      type="button"
                      aria-pressed={stemSolos[name]}
                      onClick={() => setStemSolo(name, !stemSolos[name])}
                      className={cn(
                        "h-6 rounded px-1.5 text-[10px] font-semibold uppercase",
                        stemSolos[name]
                          ? "bg-primary text-primary-foreground"
                          : "bg-surface-sunken text-muted hover:text-text",
                      )}
                    >
                      Solo
                    </button>
                  </div>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1.5}
                  step={0.01}
                  value={stemLevels[name]}
                  onChange={(event) => setStemLevel(name, Number(event.target.value))}
                  aria-label={`${STEM_LABELS[name]} level`}
                  className="w-full accent-[var(--primary)]"
                />
              </div>
            ))}
          </section>

          {analysis && analysis.chords.length > 0 ? (
            <section className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Chords</h3>
              <div className="flex flex-wrap items-center gap-1.5">
                {analysis.chords.slice(0, 24).map((chord, index) => (
                  <Badge key={`${chord.time}-${index}`} tone="neutral">
                    {formatSeconds(chord.time)} {chord.chord}
                  </Badge>
                ))}
              </div>
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}

/** The shape of the recording, with the place the playback is at. */
function Waveform({
  peaks,
  position,
  duration,
  onSeek,
}: {
  peaks: number[];
  position: number;
  duration: number;
  onSeek: (time: number) => void;
}) {
  if (peaks.length === 0) return null;

  const played = duration > 0 ? Math.min(1, position / duration) : 0;

  return (
    <button
      type="button"
      onClick={(event) => {
        if (duration <= 0) return;
        const box = event.currentTarget.getBoundingClientRect();
        const ratio = (event.clientX - box.left) / Math.max(1, box.width);
        onSeek(Math.max(0, Math.min(duration, ratio * duration)));
      }}
      className="relative flex h-16 w-full items-center gap-px overflow-hidden rounded-lg bg-surface-sunken px-1"
      aria-label="The shape of the recording"
    >
      {peaks.map((peak, index) => (
        <span
          key={index}
          className={cn(
            "w-0.5 rounded-full",
            index / peaks.length <= played ? "bg-primary" : "bg-primary/35",
          )}
          style={{ height: `${Math.max(6, Math.round(peak * 100))}%` }}
        />
      ))}
    </button>
  );
}

/** The practice modes. */
function PracticePanel({
  exercise,
  answer,
  score,
  start,
  answerExercise,
  metronomeOn,
  toggleMetronome,
  metronomeTempo,
  changeMetronomeTempo,
  rhythm,
  setRhythm,
  currentNote,
  sungNote,
  microphoneState,
  toggleMicrophone,
  comparePitch,
}: {
  exercise: IntervalExercise | null;
  answer: string | null;
  score: { answered: number; correct: number };
  start: () => void;
  answerExercise: (name: string) => void;
  metronomeOn: boolean;
  toggleMetronome: () => Promise<void>;
  metronomeTempo: number;
  changeMetronomeTempo: (value: number) => void;
  rhythm: ReturnType<typeof buildRhythmPattern>;
  setRhythm: (value: ReturnType<typeof buildRhythmPattern>) => void;
  currentNote: {
    time: number;
    pitch: { note: string; frequency: number; midi: number; cents: number; clarity: number };
  } | null;
  sungNote: { note: string; frequency: number; midi: number; cents: number; clarity: number } | null;
  microphoneState: "idle" | "asking" | "listening" | "unavailable";
  toggleMicrophone: () => Promise<void>;
  comparePitch: (sung: DetectedPitch, target: DetectedPitch) => PitchComparison;
}) {
  return (
    <div className="space-y-5">
      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Ear training</h3>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="secondary" size="sm" onClick={start}>
            <GraduationCap className="size-3.5" aria-hidden />
            {exercise ? "Next interval" : "Start"}
          </Button>
          <span className="text-[11px] text-muted">
            {score.answered} answered · {score.correct} right
          </span>
        </div>
        {exercise ? (
          <div className="flex flex-wrap gap-1.5">
            {exercise.options.map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => answerExercise(option)}
                className={cn(
                  "rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors",
                  answer === "right" && option === exercise.name
                    ? "border-success bg-success/10 text-success"
                    : answer === "wrong" && option !== exercise.name
                      ? "border-error bg-error/10 text-error"
                      : "border-border text-muted hover:border-primary hover:text-text",
                )}
              >
                {option}
              </button>
            ))}
          </div>
        ) : null}
      </section>

      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Rhythm</h3>
        <div className="flex flex-wrap items-end gap-3">
          <Button variant="secondary" size="sm" onClick={() => void toggleMetronome()}>
            <Timer className="size-3.5" aria-hidden />
            {metronomeOn ? "Stop the metronome" : "Start the metronome"}
          </Button>
          <div className="w-28">
            <Label htmlFor="studio-metronome" hint="BPM">
              Tempo
            </Label>
            <input
              id="studio-metronome"
              type="number"
              min={40}
              max={240}
              value={metronomeTempo}
              onChange={(event) => changeMetronomeTempo(Number(event.target.value) || 0)}
              className="h-9 w-full rounded-lg border border-border bg-surface px-3 text-sm text-text"
            />
          </div>
          <Button variant="ghost" size="sm" onClick={() => setRhythm(buildRhythmPattern())}>
            A new pattern
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-1">
          {rhythm.map((step) => (
            <span
              key={step.beat}
              className={cn(
                "size-3 rounded-full",
                step.struck ? (step.accent ? "bg-primary" : "bg-primary/60") : "bg-surface-sunken",
              )}
              title={step.struck ? "Struck" : "Silent"}
            />
          ))}
        </div>
      </section>

      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Vocal practice</h3>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void toggleMicrophone()}
            disabled={microphoneState === "asking"}
          >
            {microphoneState === "listening" ? "Stop listening" : "Sing along"}
          </Button>
          {microphoneState === "unavailable" ? (
            <span className="text-[11px] text-muted">
              The microphone is not available here.
            </span>
          ) : null}
        </div>
        {currentNote ? (
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="secondary">Target {currentNote.pitch.note}</Badge>
            <span className="text-[11px] text-muted">
              {currentNote.pitch.frequency.toFixed(1)} Hz ·{" "}
              {currentNote.pitch.cents > 0 ? "+" : ""}
              {Math.round(currentNote.pitch.cents)} cents
            </span>
          </div>
        ) : (
          <p className="text-[11px] text-muted">
            Read a track in the Studio to see the melody you can practise against.
          </p>
        )}
        {sungNote ? (
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="primary">Your voice {sungNote.note}</Badge>
            {currentNote ? (
              <span className="text-[11px] text-muted">
                {describeComparison(comparePitch(sungNote, currentNote.pitch))}
              </span>
            ) : null}
          </div>
        ) : null}
      </section>
    </div>
  );
}

/** A moment of time, as it is written. */
function formatSeconds(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const whole = Math.floor(seconds);
  const minutes = Math.floor(whole / 60);
  const rest = whole % 60;
  return `${minutes}:${rest.toString().padStart(2, "0")}`;
}

/** What the comparison between the voice and the melody says. */
function describeComparison(comparison: PitchComparison): string {
  const cents = Math.round(comparison.cents);
  if (comparison.verdict === "in tune") return "You are on the note.";
  return `${Math.abs(cents)} cents ${comparison.verdict}.`;
}
