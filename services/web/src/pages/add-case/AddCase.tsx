import type { FormEvent } from 'react';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { AddCaseNotice } from '@/pages/add-case/components/AddCaseNotice';
import { AddCaseResultCard } from '@/pages/add-case/components/AddCaseResultCard';
import { SearchForm } from '@/components/custom/SearchForm';
import { defaultApi } from '@/api/defaultApi';
import type { HospitalCase } from '@/api/openapi-client';
import { describeHospitalCaseError } from '@/pages/add-case/lib/hospitalCaseError';
import { PageHeader } from '@/components/custom/PageHeader';
import { useActiveCase } from '@/lib/activeCase';
import { getTrimmedOrNull } from '@/lib/input';
import { useLoadingToast, useMessageToast } from '@/lib/toast';

export function AddCasePage() {
  const [caseId, setCaseId] = useState('');
  const [result, setResult] = useState<HospitalCase | null>(null);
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

  const resetFeedback = () => {
    setResult(null);
    setError(null);
    setCreateError(null);
    setHasSearched(false);
  };

  const handleSearch = async (event: FormEvent) => {
    event.preventDefault();
    const trimmedId = getTrimmedOrNull(caseId);

    if (!trimmedId) {
      setError('Please enter a Hospital case ID.');
      setResult(null);
      setCreateError(null);
      setHasSearched(false);
      return;
    }

    setHasSearched(true);
    setLoading(true);
    setError(null);
    setResult(null);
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

    try {
      const response = await defaultApi.casesFromHospitalCasePostRaw({
        casesFromHospitalCasePostRequest: { hospitalCaseId: result.hospitalCaseId },
      });
      const data = await response.value();
      const isNew = response.raw.status === 201;
      if (isNew) {
        toast.success('Case created.', {
          description: `Case ID: ${data.caseId}, Patient ID: ${data.patientId}`,
        });
      }

      try {
        const [caseDetails, patientDetails] = await Promise.all([
          defaultApi.casesCaseIdGet({ caseId: data.caseId }),
          defaultApi.patientsPatientIdGet({ patientId: data.patientId }),
        ]);

        setActiveCase({
          caseData: { ...caseDetails, caseToken: caseDetails.caseToken ?? data.caseToken },
          patient: patientDetails,
        });
        if (!isNew) {
          const number = caseDetails.hospitalCaseId;
          toast.info('Existing case opened.', {
            duration: 10_000,
            description:
              number && number !== result.hospitalCaseId
                ? `This patient already has an active case with the number ${number}. No new case was created for ${result.hospitalCaseId}.`
                : 'This patient already has an active case. No new case was created.',
          });
        }
        navigate(`/cases/${data.caseId}`);
      } catch (hydrateError) {
        setCreateError(
          hydrateError instanceof Error ? hydrateError.message : 'The case is in the system, but its details could not be loaded.',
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
