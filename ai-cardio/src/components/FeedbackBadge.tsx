import { AlertTriangle, CheckCircle2, Info, XCircle } from 'lucide-react';
import type { FeedbackType } from '../types';
import type { FeedbackMessage } from '../types';

export interface FeedbackBadgeProps {
  feedback: FeedbackMessage;
}

const FEEDBACK_STYLES: Record<FeedbackType, { className: string; Icon: typeof CheckCircle2 }> = {
  good: { className: 'feedback-good', Icon: CheckCircle2 },
  warn: { className: 'feedback-warn', Icon: AlertTriangle },
  bad: { className: 'feedback-bad', Icon: XCircle },
  neutral: { className: 'feedback-neutral', Icon: Info },
};

/** Form feedback pill, colour-coded with a matching lucide icon. */
export function FeedbackBadge({ feedback }: FeedbackBadgeProps) {
  if (!feedback.text) return null;
  const style = FEEDBACK_STYLES[feedback.type] ?? FEEDBACK_STYLES.neutral;
  const Icon = style.Icon;

  return (
    <span
      className={`feedback-badge inline-flex items-center gap-2 ${style.className}`}
      role="status"
      aria-live="polite"
    >
      <Icon size={16} aria-hidden="true" />
      <span>{feedback.text}</span>
    </span>
  );
}
