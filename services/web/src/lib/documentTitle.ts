export const PLATFORM_NAME = 'Charité Wearables platform';

const PAGE_TITLES: Record<string, string> = {
  '/overview': 'Overview',
  '/add-case': 'Add case',
  '/account': 'Account',
  '/admin/approvals': 'Admin approvals',
  '/admin/fhir-mappings': 'FHIR mappings',
  '/admin/plugin-load': 'Plugin load',
  '/researcher/api-access': 'API access',
  '/clinical/ask': 'Ask about a patient',
  '/clinical/handover': 'Shift handover',
  '/clinical/rules': 'Watch rules',
  '/clinical/groups': 'Patient groups',
  '/plugins': 'Analysis settings',
  '/login': 'Login',
  '/register': 'Register',
  '/logout': 'Logged out',
  '/request-sent': 'Request received',
  '/error-magic_link': 'Link not valid',
  '/dev/patient-overview': 'Patient overview preview',
};

// Patient names are left out of the tab title so they don't end up in browser history.
export function getDocumentTitle(pathname: string): string {
  if (pathname === '/') {
    return PLATFORM_NAME;
  }
  const page = /^\/cases\/[^/]+(\/dashboard)?$/.test(pathname)
    ? 'Patient case'
    : pathname === '/dev/dashboard'
      ? 'Patient dashboard preview'
      : pathname === '/dev/fhir-mappings'
        ? 'FHIR mappings preview'
        : PAGE_TITLES[pathname] ?? 'Page not found';
  return `${page} | ${PLATFORM_NAME}`;
}
