// How wide the main content area is on each route.
export type PageWidth = 'full' | 'wide' | 'default';

export const PAGE_WIDTH_CLASS: Record<PageWidth, string> = {
  full: 'w-full',
  wide: 'mx-auto w-full max-w-[1600px]',
  default: 'mx-auto max-w-[1100px]',
};

const FULL_WIDTH_ROUTE = /^\/cases\/[^/]+(\/dashboard)?$/;

export function getPageWidth(pathname: string): PageWidth {
  if (FULL_WIDTH_ROUTE.test(pathname) || pathname === '/dev/dashboard') {
    return 'full';
  }
  if (pathname.startsWith('/clinical/')) {
    return 'wide';
  }
  return 'default';
}
