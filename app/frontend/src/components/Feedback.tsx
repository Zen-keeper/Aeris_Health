export interface FeedbackMessage {
  kind: 'success' | 'error';
  text: string;
}

/** One live region per kind so assistive technology announces the right priority. */
export function Feedback({ feedback }: { feedback: FeedbackMessage | null }) {
  if (!feedback) return null;
  if (feedback.kind === 'success') {
    return (
      <div className="feedback success" role="status">
        {feedback.text}
      </div>
    );
  }
  return (
    <div className="feedback error" role="alert">
      {feedback.text}
    </div>
  );
}
