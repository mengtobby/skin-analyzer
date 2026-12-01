import type { MutableRefObject } from "react";
import type { FrameHeader, Health, Report } from "../protocol/types";
import { createMessageHandler } from "./handlers";
export type Connection = "connecting" | "connected" | "reconnecting" | "paused";
/** A window hidden this long (minimised or in a background tab) closes its stream; the server
 * then releases the camera once no window is watching. Brief switches keep the stream. */
export const HIDDEN_PAUSE_MS = 10000;
interface StreamState {
  bitmapRef: MutableRefObject<ImageBitmap | null>;
  headerRef: MutableRefObject<FrameHeader | null>;
  displayHeaderRef: MutableRefObject<FrameHeader | null>;
  socketRef: MutableRefObject<WebSocket | null>;
  setHeader: (header: FrameHeader | null) => void;
  setHealth: (health: Health) => void;
  setReport: (report: Report | null) => void;
  setError: (error: string | null) => void;
  setConnection: (connection: Connection) => void;
}
export function startConnection(state: StreamState) {
  const { bitmapRef, headerRef, displayHeaderRef, socketRef, setHeader,
    setHealth, setReport, setError, setConnection } = state;
  let active = true;
  let attempt = 0;
  let generation = 0;
  let retry: ReturnType<typeof setTimeout>;
  let hideTimer: ReturnType<typeof setTimeout> | undefined;
  let paused = false;
  const connect = () => {
    if (!active) return;
    const socket = new WebSocket(
      `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/stream`,
    );
    socketRef.current = socket;
    socket.binaryType = "arraybuffer";
    socket.onopen = () => {
      if (socketRef.current !== socket) return;
      attempt = 0; setConnection("connected"); setError(null);
    };
    socket.onmessage = createMessageHandler({
      bitmapRef, headerRef, displayHeaderRef, setHealth, setReport, setError,
      isCurrent: () => active && socketRef.current === socket,
      nextGeneration: () => ++generation,
      isGeneration: (version) => version === generation,
    });
    socket.onerror = () => {
      if (active && socketRef.current === socket) setError("Stream unavailable; retrying connection.");
    };
    socket.onclose = () => {
      // Ignore sockets this client already let go of (paused, or replaced since).
      if (!active || socketRef.current !== socket) return;
      ++generation;
      socketRef.current = null;
      headerRef.current = null;
      setHeader(null);
      setConnection("reconnecting");
      retry = setTimeout(connect, Math.min(1000 * 2 ** attempt++, 15000));
    };
  };
  const pause = () => {
    paused = true;
    clearTimeout(retry);
    ++generation;
    const socket = socketRef.current;
    socketRef.current = null;
    headerRef.current = null;
    setHeader(null);
    // The server discards its findings once it releases the idle camera, and a new session
    // is not sent the null that clears them, so drop the live report here as well.
    setReport(null);
    setConnection("paused");
    socket?.close();
  };
  const onVisibility = () => {
    clearTimeout(hideTimer);
    if (document.visibilityState === "hidden") {
      hideTimer = setTimeout(pause, HIDDEN_PAUSE_MS);
    } else if (paused && active) {
      paused = false;
      attempt = 0;
      setConnection("connecting");
      connect();
    }
  };
  document.addEventListener("visibilitychange", onVisibility);
  connect();
  if (document.visibilityState === "hidden") onVisibility();  // opened minimised
  const publish = setInterval(() => setHeader(headerRef.current), 200);
  return () => {
    active = false;
    ++generation;
    clearTimeout(retry);
    clearTimeout(hideTimer);
    document.removeEventListener("visibilitychange", onVisibility);
    clearInterval(publish);
    closeStream(state);
  };
}

function closeStream({ socketRef, bitmapRef, displayHeaderRef }: StreamState): void {
  socketRef.current?.close();
  bitmapRef.current?.close();
  bitmapRef.current = null;
  displayHeaderRef.current = null;
}
