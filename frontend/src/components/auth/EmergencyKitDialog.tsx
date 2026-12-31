/**
 * Emergency Kit dialog shown after successful SRP registration.
 *
 * Displays the Secret Key (which NEVER touches the server) and provides:
 * - Copy to clipboard button
 * - Download Emergency Kit PDF (generated client-side with the actual Secret Key)
 * - Mandatory acknowledgment checkbox before closing
 *
 * The Secret Key is only shown once — if the user closes this dialog
 * without saving it, they cannot recover it from the server.
 */

import { useState, useCallback } from 'react';
import { ShieldAlert, Copy, Download, Check } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';

/** Build a self-contained HTML page for the Emergency Kit with the actual Secret Key. */
function buildEmergencyKitHTML(email: string, secretKey: string, signinUrl: string, date: string): string {
  // Escape HTML entities
  const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>TOD - Emergency Kit</title>
<style>
@page { size: A4; margin: 0; }
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; color: #1E293B; background: white; line-height: 1.5; }
.page { width: 210mm; min-height: 297mm; padding: 0; position: relative; }
.header { print-color-adjust: exact; -webkit-print-color-adjust: exact; background: #143CBD; color: white; padding: 32px 40px; display: flex; align-items: center; gap: 16px; }
.logo { width: 48px; height: 48px; background: white; border-radius: 10px; display: flex; align-items: center; justify-content: center; font-size: 28px; font-weight: 700; color: #102040; flex-shrink: 0; }
.header-text h1 { font-size: 24px; font-weight: 700; letter-spacing: -0.025em; }
.header-text p { font-size: 13px; color: #D7E4FF; margin-top: 2px; }
.content { padding: 32px 40px; }
.warning-box { background: #FEF3C7; border: 1px solid #FCD34D; border-radius: 8px; padding: 16px 20px; margin-bottom: 28px; font-size: 14px; color: #92400E; line-height: 1.6; }
.warning-box strong { display: block; margin-bottom: 4px; font-size: 14px; }
.field { margin-bottom: 20px; }
.field-label { font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; color: #64748B; margin-bottom: 6px; }
.field-value { overflow-wrap: anywhere; font-size: 15px; color: #102040; padding: 10px 14px; background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 6px; }
.secret-key-box { border: 2px dashed #1D4ACD; border-radius: 8px; padding: 18px 20px; text-align: center; background: #F0F9FF; margin-bottom: 20px; }
.secret-key-box .field-label { margin-bottom: 10px; }
.secret-key-value { font-family: 'IBM Plex Mono', 'SF Mono', 'Fira Code', Consolas, 'Courier New', monospace; font-size: 20px; font-weight: 600; letter-spacing: 0.05em; color: #102040; }
.separator { border: none; border-top: 1px solid #E2E8F0; margin: 24px 0; }
.instructions { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 8px; padding: 20px 24px; margin-bottom: 28px; }
.instructions h3 { font-size: 14px; font-weight: 600; color: #102040; margin-bottom: 12px; }
.instructions ul { list-style: none; padding: 0; }
.instructions li { font-size: 14px; color: #475569; padding: 5px 0 5px 20px; position: relative; line-height: 1.5; }
.instructions li::before { print-color-adjust: exact; -webkit-print-color-adjust: exact; content: ''; position: absolute; left: 0; top: 12px; width: 6px; height: 6px; background: #1D4ACD; border-radius: 50%; }
.instructions li.warning { color: #B91C1C; font-weight: 500; }
.instructions li.warning::before { background: #EF4444; }
.footer { position: absolute; bottom: 0; left: 0; right: 0; padding: 16px 40px; border-top: 1px solid #E2E8F0; display: flex; justify-content: space-between; align-items: center; }
.footer-text { font-size: 11px; color: #526682; }
.footer-accent { font-size: 11px; color: #1D4ACD; font-weight: 600; }
</style>
</head>
<body>
<div class="page">
  <div class="header">
    <div class="logo"><svg width="42" height="42" viewBox="0 0 40 40"><path fill="none" stroke="currentColor" stroke-width="2.8" d="M20 2 38 20 20 38 2 20Z M20 9 31 20 20 31 9 20Z"/>
    <path fill="currentColor" d="m20 13 2.7 4.3L27 20l-4.3 2.7L20 27l-2.7-4.3L13 20l4.3-2.7z"/></svg></div>
    <div class="header-text">
      <h1>Emergency Kit</h1>
      <p>The Other Dude · Account access</p>
    </div>
  </div>
  <div class="content">
    <div class="warning-box">
      <strong>Keep this document safe</strong>
      Keep your password separate from this kit. Save any MFA recovery codes in another safe place.
    </div>
    <div class="field">
      <div class="field-label">Email Address</div>
      <div class="field-value">${esc(email)}</div>
    </div>
    <div class="field">
      <div class="field-label">Sign-in URL</div>
      <div class="field-value">${esc(signinUrl)}</div>
    </div>
    <div class="secret-key-box">
      <div class="field-label">Secret Key</div>
      <div class="secret-key-value">${esc(secretKey)}</div>
    </div>
    <hr class="separator">
    <div class="instructions">
      <h3>Instructions</h3>
      <ul>
        <li>Enter your password and Secret Key at the address above to unlock your vault.</li>
        <li>If you use a passkey, complete that extra check when prompted.</li>
        <li>To replace a lost passkey, enter an unused MFA recovery code when TOD asks for your passkey. Save the new codes.</li>
        <li>Neither a recovery code nor phone sign-in can replace your Secret Key.</li>
        <li class="warning">A password reset cannot unlock the old vault or turn off MFA.</li>
      </ul>
    </div>
  </div>
  <div class="footer">
    <span class="footer-text">Generated ${esc(date)} — TOD</span>
    <span class="footer-accent">CONFIDENTIAL</span>
  </div>
</div>
</body>
</html>`;
}

interface EmergencyKitDialogProps {
  open: boolean;
  onClose: () => void;
  secretKey: string; // Formatted A3-XXXXXX-...
  email: string;
}

export function EmergencyKitDialog({
  open,
  onClose,
  secretKey,
  email,
}: EmergencyKitDialogProps) {
  const [acknowledged, setAcknowledged] = useState(false);
  const [copied, setCopied] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [showHelp, setShowHelp] = useState(false);

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(secretKey);
      setCopied(true);
      toast.success('Secret Key copied to clipboard');
      setTimeout(() => setCopied(false), 3000);
    } catch {
      // Fallback for environments without clipboard API
      const textarea = document.createElement('textarea');
      textarea.value = secretKey;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand('copy');
      document.body.removeChild(textarea);
      setCopied(true);
      toast.success('Secret Key copied to clipboard');
      setTimeout(() => setCopied(false), 3000);
    }
  }, [secretKey]);

  const handleDownloadPDF = useCallback(() => {
    setDownloading(true);
    try {
      const today = new Date().toISOString().split('T')[0];
      const html = buildEmergencyKitHTML(email, secretKey, window.location.origin, today);
      const printWindow = window.open('', '_blank');
      if (!printWindow) {
        toast.error('Pop-up blocked. Please allow pop-ups and try again.');
        return;
      }
      printWindow.document.write(html);
      printWindow.document.close();
      // Some browsers miss the load event. Only the first path should open Print.
      let printed = false;
      const printOnce = () => {
        if (printed || printWindow.closed) return;
        printed = true;
        printWindow.print();
      };
      printWindow.onload = printOnce;
      setTimeout(printOnce, 500);
      toast.success('Print dialog opened — choose "Save as PDF" to download');
    } catch {
      toast.error('Failed to generate Emergency Kit');
    } finally {
      setDownloading(false);
    }
  }, [email, secretKey]);

  return (
    <Dialog open={open} onOpenChange={() => {}}>
      <DialogContent
        className="max-w-lg [&>button.absolute]:hidden"
        onPointerDownOutside={(e) => e.preventDefault()}
        onEscapeKeyDown={(e) => e.preventDefault()}
      >
        <DialogHeader>
          <div className="flex items-center gap-3 mb-1">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-warning/10">
              <ShieldAlert className="h-5 w-5 text-warning" />
            </div>
            <DialogTitle className="text-lg">Save Your Emergency Kit</DialogTitle>
          </div>
          <DialogDescription className="text-sm leading-relaxed">
            Your Secret Key is shown below. This is the <strong>only time</strong> it
            will be displayed. You need it with your password to unlock your vault on a new device.
          </DialogDescription>
        </DialogHeader>

        {/* Secret Key Display */}
        <div className="my-4 rounded-lg border-2 border-dashed border-accent/50 bg-accent/5 p-5">
          <div className="mb-2 text-xs font-medium text-text-secondary">
            Your Secret Key
          </div>
          <div data-private className="font-mono text-lg font-semibold tracking-wide text-text-primary select-all break-all">
            {secretKey}
          </div>
          <div className="mt-2 text-xs text-text-secondary [overflow-wrap:anywhere]">
            Account: {email}
          </div>
        </div>

        {/* Action Buttons */}
        <div className="grid gap-2 min-[380px]:grid-cols-2">
          <Button type="button" variant="secondary" onClick={handleCopy} className="min-h-11 px-3">
            {copied ? (
              <>
                <Check className="h-4 w-4 text-success" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-4 w-4" />
                Copy Secret Key
              </>
            )}
          </Button>
          <Button type="button" onClick={handleDownloadPDF} disabled={downloading} className="min-h-11 px-3">
            <Download className="h-4 w-4" />
            {downloading ? 'Downloading...' : 'Download PDF'}
          </Button>
        </div>

        {/* Instructions */}
        <div className="mt-3 rounded-md bg-panel-secondary p-3 text-xs text-text-secondary leading-relaxed">
          This PDF contains your Secret Key. Print it or save it securely. Keep your password separate.
          If you use a passkey, store your MFA recovery codes separately from this kit.
        </div>

        {/* Help toggle */}
        <button
          onClick={() => setShowHelp(!showHelp)}
          className="mt-2 text-xs text-accent hover:underline"
        >
          What is a Secret Key?
        </button>
        {showHelp && (
          <div className="mt-2 rounded-md bg-elevated p-3 text-xs text-text-secondary leading-relaxed">
            Your device creates your Secret Key. TOD never receives it. The key and your password
            unlock your vault. A recovery code helps you replace a lost passkey. Neither a recovery
            code nor phone sign-in can unlock your vault. A password reset starts a new setup.
          </div>
        )}

        <DialogFooter className="flex-col items-stretch gap-3 sm:flex-col">
          {/* Acknowledgment Checkbox */}
          <label className="flex items-start gap-2.5 cursor-pointer">
            <input
              type="checkbox"
              checked={acknowledged}
              onChange={(e) => setAcknowledged(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-border accent-accent"
            />
            <span className="text-sm text-text-secondary leading-snug">
              I have saved my Secret Key and understand that it cannot be recovered
              if lost.
            </span>
          </label>

          {/* Close Button */}
          <Button type="button" onClick={onClose} disabled={!acknowledged} className="w-full min-h-11 whitespace-normal">
            I Have Saved My Emergency Kit
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
