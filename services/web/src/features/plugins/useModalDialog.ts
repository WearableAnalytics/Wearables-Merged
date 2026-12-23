import { useEffect, useRef, type MouseEvent } from 'react';

/** Opens a <dialog> over the page while its component is shown. The page behind it does not scroll. */
export function useModalDialog() {
  const dialogRef = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || dialog.open) return;
    dialog.showModal();
    const { overflow } = document.body.style;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = overflow;
    };
  }, []);
  const close = () => dialogRef.current?.close();
  const closeOnBackdrop = (event: MouseEvent) => {
    if (event.target === event.currentTarget) close();
  };
  return { dialogRef, close, closeOnBackdrop };
}
