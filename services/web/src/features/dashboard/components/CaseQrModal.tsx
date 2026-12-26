import { useEffect, useState } from 'react';
import QRCode from 'qrcode';
import { Copy, Eye, EyeOff, Maximize2, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { PatientSidebarMeta } from '../PatientDashboard';

type CaseQrModalProps = {
  open: boolean;
  onClose: () => void;
  meta: PatientSidebarMeta;
  patientAge: number | null;
};

export function CaseQrModal({ open, onClose, meta, patientAge }: CaseQrModalProps) {
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [qrRevealed, setQrRevealed] = useState<boolean>(false);
  const [qrExpanded, setQrExpanded] = useState<boolean>(false);
  const [copiedToken, setCopiedToken] = useState<boolean>(false);

  useEffect(() => {
    setQrRevealed(false);
    setQrExpanded(false);
    if (!open) return;
    let cancelled = false;
    void QRCode.toDataURL(meta.caseToken, { width: 560, margin: 1 }).then((url) => {
      if (!cancelled) setQrDataUrl(url);
    });
    return () => {
      cancelled = true;
    };
  }, [open, meta.caseToken]);

  return (
    <>
      {/* Case Data */}
      {open ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => onClose()}
        >
          <div
            className="surface-card max-h-[88vh] w-full max-w-2xl overflow-y-auto overflow-x-hidden p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-border pb-3">
              <h2 className="text-base font-semibold text-foreground">Case Data & Study QR</h2>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                onClick={() => onClose()}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-[minmax(0,1fr)_196px]">
              <div className="min-w-0 space-y-3 text-xs">
                <div>
                  <p className="mb-1.5 font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                    Patient
                  </p>
                  <div className="space-y-1.5">
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Patient ID</div>
                      <div className="font-mono text-foreground break-all">{meta.patientId}</div>
                    </div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <div className="rounded-lg border border-border px-3 py-2">
                        <div className="text-[10px] uppercase text-muted-foreground">First Name</div>
                        <div className="font-medium text-foreground">{meta.firstName}</div>
                      </div>
                      <div className="rounded-lg border border-border px-3 py-2">
                        <div className="text-[10px] uppercase text-muted-foreground">Last Name</div>
                        <div className="font-medium text-foreground">{meta.lastName}</div>
                      </div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Birth Date</div>
                      <div className="font-medium text-foreground">
                        {meta.birthDate}
                        {patientAge !== null ? ` (${patientAge} yrs)` : ''}
                      </div>
                    </div>
                  </div>
                </div>

                <div>
                  <p className="mb-1.5 font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                    Case
                  </p>
                  <div className="space-y-1.5">
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Case ID</div>
                      <div className="font-mono text-foreground break-all">{meta.caseId}</div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Status</div>
                      <div className="font-medium text-foreground">{meta.status}</div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] uppercase text-muted-foreground">
                          Case Token
                        </span>
                        <button
                          type="button"
                          onClick={() => {
                            void navigator.clipboard?.writeText(meta.caseToken);
                            setCopiedToken(true);
                            setTimeout(() => setCopiedToken(false), 1500);
                          }}
                          className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                        >
                          <Copy className="h-3 w-3" />
                          {copiedToken ? 'Copied' : 'Copy'}
                        </button>
                      </div>
                      <div className="truncate font-mono text-foreground">{meta.caseToken}</div>
                    </div>
                  </div>
                </div>
              </div>

              <div className="flex flex-col items-center justify-start gap-2 rounded-xl border border-border bg-muted/20 p-3">
                <span className="text-[11px] font-medium text-muted-foreground">
                  App Pairing QR
                </span>
                {qrDataUrl ? (
                  <button
                    type="button"
                    onClick={() => setQrRevealed((v) => !v)}
                    aria-label={qrRevealed ? 'Hide QR code' : 'Reveal QR code'}
                    className="group relative h-36 w-36 overflow-hidden rounded-lg bg-white p-1.5 focus:outline-none focus:ring-2 focus:ring-primary/50"
                  >
                    <img
                      src={qrDataUrl}
                      alt="Case QR Code"
                      className={`h-full w-full select-none transition-all duration-200 ${qrRevealed ? 'blur-0' : 'blur-md scale-95 opacity-80'
                        }`}
                    />
                    {!qrRevealed ? (
                      <span className="absolute inset-0 flex items-center justify-center bg-black/25">
                        <span className="inline-flex items-center gap-1.5 rounded-full bg-background/95 px-2.5 py-1 text-[11px] font-medium text-foreground shadow-sm ring-1 ring-border">
                          <Eye className="h-3.5 w-3.5" />
                          Show QR
                        </span>
                      </span>
                    ) : null}
                  </button>
                ) : (
                  <div className="h-36 w-36 animate-pulse rounded-lg bg-muted" />
                )}
                {qrRevealed ? (
                  <div className="flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => {
                        setQrRevealed(false);
                        setQrExpanded(false);
                      }}
                      className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                    >
                      <EyeOff className="h-3 w-3" />
                      Hide QR
                    </button>
                    <button
                      type="button"
                      onClick={() => setQrExpanded(true)}
                      className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                    >
                      <Maximize2 className="h-3 w-3" />
                      Enlarge
                    </button>
                  </div>
                ) : null}
                <span className="text-center text-[10px] text-muted-foreground">
                  {qrRevealed
                    ? 'Scan in Wearables mobile app to link this case'
                    : 'Click to reveal QR code for pairing'}
                </span>
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {open && qrRevealed && qrExpanded && qrDataUrl ? (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/75 p-4"
          onClick={() => setQrExpanded(false)}
        >
          <div
            className="surface-card flex flex-col items-center gap-3 p-6"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex w-full items-center justify-between gap-4">
              <span className="text-sm font-semibold text-foreground">App Pairing QR</span>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                onClick={() => setQrExpanded(false)}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
            <img
              src={qrDataUrl}
              alt="Enlarged Case QR Code"
              className="w-[min(78vw,78vh,460px)] aspect-square rounded-xl bg-white p-3"
            />
            <span className="text-xs text-muted-foreground">
              Scan in Wearables mobile app to link this case
            </span>
          </div>
        </div>
      ) : null}
    </>
  );
}
