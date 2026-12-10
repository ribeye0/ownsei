import { useCallback, useMemo, useReducer, useRef } from "react";
import type { PlaybackCue } from "./playback";
import { cueBoundaries, cueInterval } from "./transcriptFollow";

// The player's local clock drives its seek bar. The transcript only needs an
// update when the set of active lines changes (including gaps and overlaps).
export function useTranscriptClock(cues: readonly PlaybackCue[]) {
  const boundaries = useMemo(() => cueBoundaries(cues), [cues]);
  const position = useRef(0);
  const [, invalidate] = useReducer((n: number) => n + 1, 0);
  const setTime = useCallback((seconds: number) => {
    if (!Number.isFinite(seconds)) return;
    const previous = position.current;
    position.current = seconds;
    if (cueInterval(boundaries, previous) !== cueInterval(boundaries, seconds)) invalidate();
  }, [boundaries]);
  return { now: position.current, setTime };
}
