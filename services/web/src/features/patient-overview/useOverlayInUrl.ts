import { useCallback, useEffect, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

const PARAM = 'view';
const VALUE = 'tiles';

/**
 * Keeps the open overlay in the address (`?view=tiles`). It survives a reload, and the browser's
 * back button closes it.
 */
export function useOverlayInUrl() {
  const { search, state } = useLocation();
  const navigate = useNavigate();
  const open = new URLSearchParams(search).get(PARAM) === VALUE;
  const openedHere = Boolean((state as { overlayOpenedHere?: boolean } | null)?.overlayOpenedHere);

  // Going back takes a moment. A second Esc in between must not go back twice.
  const closing = useRef(false);
  useEffect(() => {
    closing.current = false;
  }, [open]);

  const openOverlay = useCallback(() => {
    const params = new URLSearchParams(search);
    params.set(PARAM, VALUE);
    void navigate({ search: params.toString() }, { state: { overlayOpenedHere: true } });
  }, [navigate, search]);

  const closeOverlay = useCallback(() => {
    if (closing.current) return;
    closing.current = true;
    if (openedHere) {
      void navigate(-1);
      return;
    }
    const params = new URLSearchParams(search);
    params.delete(PARAM);
    void navigate({ search: params.toString() }, { replace: true });
  }, [navigate, openedHere, search]);

  return { open, openOverlay, closeOverlay };
}
