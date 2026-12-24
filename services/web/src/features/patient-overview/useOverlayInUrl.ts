import { useCallback, useEffect, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

const PARAM = 'view';

/** First the settings, then the tiles. */
export type OverviewView = 'settings' | 'tiles';

/**
 * Keeps the open overlay in the address (`?view=settings` or `?view=tiles`). It survives a reload,
 * and the browser's back button closes it.
 */
export function useOverlayInUrl() {
  const { search, state } = useLocation();
  const navigate = useNavigate();
  const param = new URLSearchParams(search).get(PARAM);
  const view: OverviewView | null = param === 'settings' || param === 'tiles' ? param : null;
  const openedHere = Boolean((state as { overlayOpenedHere?: boolean } | null)?.overlayOpenedHere);

  // Going back takes a moment. A second Esc in between must not go back twice.
  const closing = useRef(false);
  useEffect(() => {
    closing.current = false;
  }, [view]);

  const openOverlay = useCallback(() => {
    const params = new URLSearchParams(search);
    params.set(PARAM, 'settings');
    void navigate({ search: params.toString() }, { state: { overlayOpenedHere: true } });
  }, [navigate, search]);

  // Replaces the address, so that one step back always closes the overlay
  const changeView = useCallback(
    (next: OverviewView) => {
      if (closing.current) return;
      const params = new URLSearchParams(search);
      params.set(PARAM, next);
      void navigate({ search: params.toString() }, { replace: true, state });
    },
    [navigate, search, state],
  );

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

  return { view, openOverlay, changeView, closeOverlay };
}
