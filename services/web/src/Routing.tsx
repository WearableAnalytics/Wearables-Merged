import { Route, Routes } from 'react-router-dom';
import { AddCasePage } from './pages/add-case/AddCase';
import { OverviewPage } from './pages/Overview';
import { LogoutPage } from './pages/Logout';
import { NotFoundPage } from './pages/NotFound';
import { CasePage } from './pages/case/CasePage';
import { PrivateRoute } from './components/PrivateRoute';
import { LandingPage } from './pages/Landing';
import { ErrorMagicLinkPage } from './pages/ErrorMagicLink';
import { AdminApprovalsPage } from './pages/AdminApprovals';
import { AdminFhirMappingsPage } from './pages/AdminFhirMappings';
import { AdminPluginLoadPage } from './pages/AdminPluginLoad';
import { AccountPage } from './pages/Account';
import { AuthRequestSentPage } from './pages/AuthRequestSent';
import { AccessPage } from './pages/Access';
import { LoginPage } from './pages/Login';
import { RegisterPage } from './pages/Register';
import { ResearcherApiAccessPage } from './pages/ResearcherApiAccess';
import { DashboardPreviewPage } from './features/dashboard/DashboardPreviewPage';
import { CaseDashboardPage } from './features/dashboard/CaseDashboardPage';
import { PatientOverviewPreviewPage } from './features/patient-overview/PatientOverviewPreviewPage';
import { AskPage } from './features/clinical/pages/AskPage';
import { HandoverPage } from './features/clinical/pages/HandoverPage';
import { RulesPage } from './features/clinical/pages/RulesPage';
import { PluginSettingsPage } from './features/plugins/PluginSettingsPage';
import { GroupsPage } from './features/clinical/pages/GroupsPage';

export function Routing() {
  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route
        path="/overview"
        element={
          <PrivateRoute requirePractitionerOrAdmin>
            <OverviewPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/cases/:caseId"
        element={
          <PrivateRoute requirePractitionerOrAdmin>
            <CasePage />
          </PrivateRoute>
        }
      />
      <Route
        path="/cases/:caseId/dashboard"
        element={
          <PrivateRoute requirePractitionerOrAdmin>
            <CaseDashboardPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/add-case"
        element={
          <PrivateRoute requirePractitionerOrAdmin>
            <AddCasePage />
          </PrivateRoute>
        }
      />
      <Route
        path="/clinical/ask"
        element={
          <PrivateRoute requirePractitionerOrAdmin>
            <AskPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/clinical/handover"
        element={
          <PrivateRoute requirePractitionerOrAdmin>
            <HandoverPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/clinical/rules"
        element={
          <PrivateRoute requirePractitionerOrAdmin>
            <RulesPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/clinical/groups"
        element={
          <PrivateRoute requirePractitionerOrAdmin>
            <GroupsPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/logout"
        element={<LogoutPage />}
      />
      <Route
        path="/account"
        element={
          <PrivateRoute>
            <AccountPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/admin/approvals"
        element={
          <PrivateRoute requireAdmin>
            <AdminApprovalsPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/admin/fhir-mappings"
        element={
          <PrivateRoute requireAdmin>
            <AdminFhirMappingsPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/admin/plugin-load"
        element={
          <PrivateRoute requireAdmin>
            <AdminPluginLoadPage />
          </PrivateRoute>
        }
      />
      <Route
        path="/researcher/api-access"
        element={
          <PrivateRoute requireResearcherOrAdmin>
            <ResearcherApiAccessPage />
          </PrivateRoute>
        }
      />
      {/* The BFF decides by the roles of each plugin what the page offers. */}
      <Route
        path="/plugins"
        element={
          <PrivateRoute>
            <PluginSettingsPage />
          </PrivateRoute>
        }
      />
      <Route path="/request-sent" element={<AuthRequestSentPage />} />
      <Route path="/access" element={<AccessPage />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route path="/error-magic_link" element={<ErrorMagicLinkPage />} />
      {import.meta.env.DEV ? (
        <>
          <Route path="/dev/dashboard" element={<DashboardPreviewPage />} />
          <Route path="/dev/patient-overview" element={<PatientOverviewPreviewPage />} />
          <Route path="/dev/fhir-mappings" element={<AdminFhirMappingsPage />} />
        </>
      ) : null}
      <Route
        path="*"
        element={<NotFoundPage />}
      />
    </Routes>
  );
}
