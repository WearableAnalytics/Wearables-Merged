import { useCallback, useState } from 'react';

const STORAGE_KEY = 'wearables.patientOverview.autoUpdate';

function isOn(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEY) !== 'off';
  } catch {
    return true;
  }
}

/** Whether the overview updates itself. On until switched off, remembered in this browser. */
export function useAutoUpdate(): [boolean, (on: boolean) => void] {
  const [autoUpdate, setState] = useState(isOn);

  const setAutoUpdate = useCallback((on: boolean) => {
    try {
      window.localStorage.setItem(STORAGE_KEY, on ? 'on' : 'off');
    } catch {
      // Storage is full or blocked: the choice then lasts until the overlay is closed.
    }
    setState(on);
  }, []);

  return [autoUpdate, setAutoUpdate];
}
