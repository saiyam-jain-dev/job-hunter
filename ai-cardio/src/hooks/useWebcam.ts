import { useCallback, useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';

export type CameraFacing = 'user' | 'environment';

export interface UseWebcamOptions {
  facingMode?: CameraFacing;
}

export interface UseWebcamReturn {
  videoRef: RefObject<HTMLVideoElement | null>;
  stream: MediaStream | null;
  error: string | null;
  isReady: boolean;
  start: (cameraFacing?: CameraFacing) => Promise<void>;
  stop: () => void;
}

function describeCameraError(err: unknown): string {
  if (err instanceof DOMException) {
    switch (err.name) {
      case 'NotAllowedError':
        return 'Camera permission denied. Allow camera access in your browser settings, then try again.';
      case 'NotFoundError':
      case 'OverconstrainedError':
        return 'No camera found. Connect a camera and try again.';
      case 'NotReadableError':
        return 'Camera is busy or blocked by another app. Close other apps using the camera and try again.';
      case 'SecurityError':
        return 'Camera access is only available on a secure (HTTPS) page.';
      default:
        return `Could not start the camera: ${err.message}`;
    }
  }
  if (err instanceof Error) return `Could not start the camera: ${err.message}`;
  return 'Could not start the camera.';
}

/**
 * Owns a getUserMedia video stream and attaches it to `videoRef`.
 * Call `start()` (optionally overriding the facing mode); tracks are
 * stopped on `stop()` and on unmount.
 */
export function useWebcam(options?: UseWebcamOptions): UseWebcamReturn {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isReady, setIsReady] = useState(false);
  const streamRef = useRef<MediaStream | null>(null);
  const startPromiseRef = useRef<Promise<void> | null>(null);
  const defaultFacingRef = useRef<CameraFacing>(options?.facingMode ?? 'user');

  const optionFacing = options?.facingMode;
  useEffect(() => {
    if (optionFacing) defaultFacingRef.current = optionFacing;
  }, [optionFacing]);

  const stop = useCallback(() => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    const video = videoRef.current;
    if (video) {
      video.pause();
      video.srcObject = null;
    }
    setStream(null);
    setIsReady(false);
  }, []);

  const start = useCallback(
    async (cameraFacing?: CameraFacing): Promise<void> => {
      // De-duplicate concurrent starts (e.g. StrictMode double effects).
      if (startPromiseRef.current) return startPromiseRef.current;

      const facingMode = cameraFacing ?? defaultFacingRef.current;

      const run = async (): Promise<void> => {
        setError(null);
        // Release any previous stream before requesting a new one.
        if (streamRef.current) {
          streamRef.current.getTracks().forEach((track) => track.stop());
          streamRef.current = null;
        }

        if (!navigator.mediaDevices?.getUserMedia) {
          setError('Camera access is not supported in this browser.');
          setIsReady(false);
          return;
        }

        let mediaStream: MediaStream;
        try {
          mediaStream = await navigator.mediaDevices.getUserMedia({
            video: {
              facingMode: { ideal: facingMode },
              width: { ideal: 1280 },
              height: { ideal: 720 },
              frameRate: { ideal: 30 },
            },
            audio: false,
          });
        } catch (err) {
          setError(describeCameraError(err));
          setIsReady(false);
          return;
        }

        streamRef.current = mediaStream;
        setStream(mediaStream);

        const video = videoRef.current;
        if (video) {
          video.srcObject = mediaStream;
          video.muted = true;
          video.playsInline = true;
          try {
            await video.play();
          } catch {
            // Autoplay may be rejected before metadata is ready; the
            // `loadedmetadata`/`canplay` listeners below flip readiness.
          }
          if (video.readyState >= HTMLMediaElement.HAVE_METADATA) {
            setIsReady(true);
          }
        } else {
          setIsReady(true);
        }
      };

      const promise = run();
      startPromiseRef.current = promise;
      try {
        await promise;
      } finally {
        if (startPromiseRef.current === promise) startPromiseRef.current = null;
      }
    },
    [],
  );

  // Flip readiness once enough video data is available.
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const onReady = () => setIsReady(true);
    video.addEventListener('loadedmetadata', onReady);
    video.addEventListener('canplay', onReady);
    if (video.readyState >= HTMLMediaElement.HAVE_METADATA && streamRef.current) {
      setIsReady(true);
    }
    return () => {
      video.removeEventListener('loadedmetadata', onReady);
      video.removeEventListener('canplay', onReady);
    };
  }, [stream]);

  // Cleanup tracks on unmount.
  useEffect(() => {
    const capturedStreamRef = streamRef;
    const capturedVideoRef = videoRef;
    return () => {
      if (capturedStreamRef.current) {
        capturedStreamRef.current.getTracks().forEach((track) => track.stop());
        capturedStreamRef.current = null;
      }
      if (capturedVideoRef.current) {
        capturedVideoRef.current.srcObject = null;
      }
    };
  }, []);

  return { videoRef, stream, error, isReady, start, stop };
}
