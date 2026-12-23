import type { FormEvent } from 'react';
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { AddCaseNotice } from '@/pages/add-case/components/AddCaseNotice';
import { AddCaseResultCard } from '@/pages/add-case/components/AddCaseResultCard';
import { SearchForm } from '@/components/custom/SearchForm';
import { defaultApi } from '@/api/defaultApi';
import type { CaseCreated, HospitalCase } from '@/api/openapi-client';
import { describeHospitalCaseError } from '@/pages/add-case/lib/hospitalCaseError';
import { PageHeader } from '@/components/custom/PageHeader';
import { useActiveCase } from '@/lib/activeCase';
import { getTrimmedOrNull } from '@/lib/input';
import { useLoadingToast, useMessageToast } from '@/lib/toast';

export function AddCasePage() {
  const [caseId, setCaseId] = useState('');
  const [result, setResult] = useState<HospitalCase | null>(null);
  const [created, setCreated] = useState<CaseCreated | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const navigate = useNavigate();
  const { setActiveCase } = useActiveCase();
  const emptySearchMessage =
    !loading && !error && !result && hasSearched
      ? 'Search for a Hospital case by entering its ID above.'
      : null;
  useLoadingToast('add-case-loading', loading, 'Searching for case…');
  useMessageToast('info', 'add-case-empty', emptySearchMessage);

  useEffect(() => {
    if (created) {
      toast.success('Case created.', {
        id: 'add-case-created',
        description: `Case ID: ${created.caseId}, Patient ID: ${created.patientId}`,
      });
    } else {
      toast.dismiss('add-case-created');
    }
  }, [created]);

  const resetFeedback = () => {
    setResult(null);
    setError(null);
    setCreated(null);
    setCreateError(null);
    setHasSearched(false);
  };

  const handleSearch = async (event: FormEvent) => {
    event.preventDefault();
    const trimmedId = getTrimmedOrNull(caseId);

    if (!trimmedId) {
      setError('Please enter a Hospital case ID.');
      setResult(null);
      setCreated(null);
      setCreateError(null);
      setHasSearched(false);
      return;
    }

    setHasSearched(true);
    setLoading(true);
    setError(null);
    setResult(null);
    setCreated(null);
    setCreateError(null);

    try {
      const data = await defaultApi.hospitalCasesHospitalCaseIdGet({ hospitalCaseId: trimmedId });
      setResult(data);
    } catch (err) {
      setError(await describeHospitalCaseError(err, 'Unable to look up the case.'));
    } finally {
      setLoading(false);
    }
  };

  const handleCreate = async () => {
    if (!result?.hospitalCaseId || creating) return;

    setCreating(true);
    setCreateError(null);
    setCreated(null);

    try {
      const data = await defaultApi.casesFromHospitalCasePost({
        casesFromHospitalCasePostRequest: { hospitalCaseId: result.hospitalCaseId },
      });
      setCreated(data);

      try {
        const [caseDetails, patientDetails] = await Promise.all([
          defaultApi.casesCaseIdGet({ caseId: data.caseId }),
          defaultApi.patientsPatientIdGet({ patientId: data.patientId }),
        ]);

        setActiveCase({
          caseData: { ...caseDetails, caseToken: caseDetails.caseToken ?? data.caseToken },
          patient: patientDetails,
        });
        navigate(`/cases/${data.caseId}`);
      } catch (hydrateError) {
        setCreateError(
          hydrateError instanceof Error ? hydrateError.message : 'Case created but failed to load details.',
        );
      }
    } catch (err) {
      setCreateError(await describeHospitalCaseError(err, 'Unable to add the case.'));
    } finally {
      setCreating(false);
    }
  };

  return (
    <>
      <PageHeader
        label="Add Case"
        title="Add a Case"
        description="Search for an existing Hospital case by ID."
      />

      <div className="flex min-h-[70vh] items-start justify-center pt-8 md:pt-12">
        <div className="w-full max-w-3xl px-4">
          <SearchForm
            value={caseId}
            loading={loading}
            onChange={(value) => setCaseId(value)}
            onFocusReset={resetFeedback}
            onSubmit={handleSearch}
            inputId="case-search"
            inputLabel="Search for a Hospital case by ID"
            inputType="search"
            inputMode="text"
            placeholder="Enter Hospital case ID"
          />

          <div className="mt-6 space-y-3 min-h-[240px]">
            {!loading && !error && result ? (
              <AddCaseResultCard
                caseData={result}
                creating={creating}
                onCreate={handleCreate}
              />
            ) : null}
            <div role="alert">
              {error || createError ? <AddCaseNotice tone="error" message={error ?? createError ?? ''} /> : null}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
