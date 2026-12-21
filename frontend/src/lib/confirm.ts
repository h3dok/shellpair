import { type Confirming, useWorkspace } from "@/lib/workspace-store";

/**
 * Ask the operator in the app's dialog (`ConfirmHost` in `tab-area.tsx`) instead of the browser's
 * `window.confirm`: true when they confirm, false on Cancel or Esc. A new question answers an
 * open one with false.
 */
export function askConfirm(question: Omit<Confirming, "answer">): Promise<boolean> {
  return new Promise((answer) => {
    const { confirming, setConfirming } = useWorkspace.getState();
    confirming?.answer(false);
    setConfirming({ ...question, answer });
  });
}
