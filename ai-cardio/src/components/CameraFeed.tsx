import type { RefObject } from 'react';
import { PoseOverlay } from './PoseOverlay';
import { drawPoseOnCanvas } from './PoseOverlay';
import type { NormalizedPose } from '../types';

export { drawPoseOnCanvas };
export type { DrawPoseOptions } from './PoseOverlay';

export interface CameraFeedProps {
  videoRef: RefObject<HTMLVideoElement | null>;
  pose: NormalizedPose | null;
  mirrored: boolean;
  showSkeleton: boolean;
  className?: string;
}

/**
 * Mirrored <video> with a skeleton canvas overlay.
 * The video CSS is flipped when `mirrored` is set and the canvas
 * drawing flips x by the same amount, so overlay and video align.
 */
export function CameraFeed({ videoRef, pose, mirrored, showSkeleton, className }: CameraFeedProps) {
  return (
    <div className={`camera-frame aspect-video w-full ${className ?? ''}`}>
      <video
        ref={videoRef}
        className="camera-video absolute inset-0 h-full w-full object-cover"
        style={{ transform: mirrored ? 'scaleX(-1)' : 'none' }}
        playsInline
        muted
        autoPlay
      />
      <PoseOverlay videoRef={videoRef} pose={pose} mirrored={mirrored} showSkeleton={showSkeleton} />
    </div>
  );
}
