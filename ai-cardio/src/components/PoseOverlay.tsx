import { useEffect, useRef } from 'react';
import type { RefObject } from 'react';
import { POSE_CONNECTIONS } from '../vision';
import type { NormalizedPose } from '../types';

export interface DrawPoseOptions {
  /** Flip x coordinates so the skeleton matches a mirrored video. */
  mirrored?: boolean;
  /** When false, the canvas is simply cleared. */
  showSkeleton?: boolean;
}

const GOOD_LINE = '#e3905b'; // fitness-400
const GOOD_DOT = '#4ade80'; // green-400
const DIM = 'rgba(255, 255, 255, 0.22)';
const DIM_DOT = 'rgba(255, 255, 255, 0.30)';

/**
 * Draws a normalized pose skeleton onto a canvas.
 *
 * The canvas backing store is expected to have the same aspect ratio
 * as the video frame (see PoseOverlay sizing); with CSS
 * `object-cover` on both elements the drawing then aligns with the
 * displayed video even when the container crops the frame.
 * Coordinates are normalized (0..1); when `mirrored` is set, x is
 * flipped so the skeleton tracks a CSS-mirrored <video>.
 */
export function drawPoseOnCanvas(
  canvas: HTMLCanvasElement,
  pose: NormalizedPose | null,
  opts?: DrawPoseOptions,
): void {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const width = canvas.width;
  const height = canvas.height;
  ctx.clearRect(0, 0, width, height);

  if (!pose || opts?.showSkeleton === false || width === 0 || height === 0) return;

  const mirrored = opts?.mirrored ?? false;
  const toX = (x: number) => (mirrored ? (1 - x) * width : x * width);
  const toY = (y: number) => y * height;
  const lineWidth = Math.max(2, width * 0.005);
  const dotRadius = Math.max(2.5, width * 0.007);

  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';

  for (const connection of POSE_CONNECTIONS) {
    const [aIndex, bIndex] = connection;
    if (aIndex === undefined || bIndex === undefined) continue;
    const a = pose.landmarks[aIndex];
    const b = pose.landmarks[bIndex];
    if (!a || !b) continue;
    const trusted = a.visibility > 0.6 && b.visibility > 0.6;
    ctx.strokeStyle = trusted ? GOOD_LINE : DIM;
    ctx.lineWidth = trusted ? lineWidth : Math.max(1.5, lineWidth * 0.7);
    ctx.beginPath();
    ctx.moveTo(toX(a.x), toY(a.y));
    ctx.lineTo(toX(b.x), toY(b.y));
    ctx.stroke();
  }

  for (const landmark of pose.landmarks) {
    if (!landmark) continue;
    ctx.fillStyle = landmark.visibility > 0.6 ? GOOD_DOT : DIM_DOT;
    ctx.beginPath();
    ctx.arc(toX(landmark.x), toY(landmark.y), dotRadius, 0, Math.PI * 2);
    ctx.fill();
  }
}

export interface PoseOverlayProps {
  videoRef: RefObject<HTMLVideoElement | null>;
  pose: NormalizedPose | null;
  mirrored: boolean;
  showSkeleton: boolean;
  className?: string;
}

/**
 * Canvas overlay sized to the video frame (devicePixelRatio capped
 * at 2) that redraws the skeleton whenever the pose changes.
 */
export function PoseOverlay({ videoRef, pose, mirrored, showSkeleton, className }: PoseOverlayProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    const video = videoRef.current;
    if (!canvas || !video) return;

    const syncSize = () => {
      const videoWidth = video.videoWidth;
      const videoHeight = video.videoHeight;
      if (videoWidth > 0 && videoHeight > 0) {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const nextWidth = Math.round(videoWidth * dpr);
        const nextHeight = Math.round(videoHeight * dpr);
        if (canvas.width !== nextWidth || canvas.height !== nextHeight) {
          canvas.width = nextWidth;
          canvas.height = nextHeight;
        }
      }
      drawPoseOnCanvas(canvas, pose, { mirrored, showSkeleton });
    };

    syncSize();

    video.addEventListener('loadedmetadata', syncSize);
    video.addEventListener('resize', syncSize);

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined' && video.parentElement) {
      observer = new ResizeObserver(syncSize);
      observer.observe(video.parentElement);
    }

    return () => {
      video.removeEventListener('loadedmetadata', syncSize);
      video.removeEventListener('resize', syncSize);
      observer?.disconnect();
    };
  }, [videoRef, pose, mirrored, showSkeleton]);

  return (
    <canvas
      ref={canvasRef}
      className={`camera-canvas object-cover ${className ?? ''}`}
      aria-hidden="true"
    />
  );
}
