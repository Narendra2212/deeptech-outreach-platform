import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { X } from 'lucide-react';
import { Button } from './Button';

interface SlideOverProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  children: ReactNode;
  footer?: ReactNode;
  width?: 'md' | 'lg' | 'xl';
}

const widthMap = {
  md: 'max-w-md',
  lg: 'max-w-xl',
  xl: 'max-w-2xl',
};

export function SlideOver({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  width = 'lg',
}: SlideOverProps) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label={title}>
      <div
        className="fixed inset-0 bg-slate-950/40 backdrop-blur-[1px] transition-opacity"
        onClick={onClose}
      />
      <div
        className={`animate-drawer-in relative z-10 flex h-full w-full ${widthMap[width]} flex-col border-l border-[var(--border)] bg-[var(--surface-solid,var(--surface))] shadow-[var(--shadow-lg)]`}
      >
        <div className="flex items-start justify-between gap-3 border-b border-[var(--border)] px-5 py-4">
          <div className="min-w-0">
            <h2 className="text-base font-semibold text-[var(--ink)]">{title}</h2>
            {description ? <p className="mt-0.5 text-xs text-[var(--muted)]">{description}</p> : null}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close panel"
            className="rounded-md p-1.5 text-[var(--muted)] hover:bg-[var(--surface-subtle)] hover:text-[var(--ink)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-5 py-4">{children}</div>
        {footer ? (
          <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] bg-[var(--surface-subtle)]/50 px-5 py-3">
            {footer}
          </div>
        ) : null}
      </div>
    </div>
  );
}

export interface FieldDef {
  name: string;
  label: string;
  type?: 'text' | 'email' | 'number' | 'date' | 'datetime-local' | 'textarea' | 'select' | 'checkbox' | 'password';
  placeholder?: string;
  required?: boolean;
  options?: { value: string; label: string }[] | string[];
  defaultValue?: string | number | boolean;
  hint?: string;
  span?: 1 | 2;
}

interface FormDrawerProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  fields: FieldDef[];
  submitLabel?: string;
  onSubmit: (values: Record<string, any>) => Promise<void>;
}

export function FormDrawer({
  open,
  onClose,
  title,
  description,
  fields,
  submitLabel = 'Save',
  onSubmit,
}: FormDrawerProps) {
  const [values, setValues] = useState<Record<string, any>>({});
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const formId = useId();
  const fieldsRef = useRef(fields);
  fieldsRef.current = fields;

  // Initialize only when the drawer opens (or title changes), NOT on parent re-renders
  // that pass a fresh inline `fields` array reference while the user is typing.
  useEffect(() => {
    if (!open) return;
    const init: Record<string, any> = {};
    for (const f of fieldsRef.current) {
      init[f.name] = f.defaultValue ?? (f.type === 'checkbox' ? false : '');
    }
    setValues(init);
    setError(null);
  }, [open, title]);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      // Omit blank optional strings so strict Pydantic v2 (extra="forbid") optional
      // dates/decimals/URLs/enums receive undefined instead of "" (preventing 422s).
      const cleaned: Record<string, any> = {};
      for (const f of fieldsRef.current) {
        const v = values[f.name];
        if (!f.required && typeof v === 'string' && v.trim() === '') {
          continue;
        }
        cleaned[f.name] = v;
      }
      await onSubmit(cleaned);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save changes');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <SlideOver
      open={open}
      onClose={onClose}
      title={title}
      description={description}
      footer={
        <>
          <Button variant="secondary" type="button" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form={formId} loading={submitting}>
            {submitLabel}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={handleSubmit} className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        {error ? (
          <div className="col-span-full rounded-md border border-[var(--bad-border)] bg-[var(--bad-bg)] px-3 py-2 text-xs text-[var(--bad-ink)]">
            {error}
          </div>
        ) : null}
        {fields.map((field) => {
          const spanClass = field.span === 1 ? 'sm:col-span-1' : 'sm:col-span-2';
          const val = values[field.name] ?? '';
          const setVal = (next: any) => setValues((prev) => ({ ...prev, [field.name]: next }));

          if (field.type === 'checkbox') {
            return (
              <label key={field.name} className={`${spanClass} flex items-center gap-2.5 text-sm text-[var(--ink)] cursor-pointer`}>
                <input
                  type="checkbox"
                  checked={Boolean(val)}
                  onChange={(e) => setVal(e.target.checked)}
                  className="h-4 w-4 rounded border-[var(--border-strong)] accent-[var(--accent)]"
                />
                <span>{field.label}</span>
              </label>
            );
          }

          return (
            <div key={field.name} className={spanClass}>
              <label className="mb-1 block text-xs font-medium text-[var(--ink)]">
                {field.label}
                {field.required ? <span className="ml-0.5 text-[var(--bad-ink)]">*</span> : null}
              </label>
              {field.type === 'textarea' ? (
                <textarea
                  rows={4}
                  required={field.required}
                  value={val}
                  placeholder={field.placeholder}
                  onChange={(e) => setVal(e.target.value)}
                  className="w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 py-2 text-sm text-[var(--ink)] placeholder:text-[var(--subtle)] focus:border-[var(--accent)] focus:outline-none"
                />
              ) : field.type === 'select' ? (
                <select
                  required={field.required}
                  value={val}
                  onChange={(e) => setVal(e.target.value)}
                  className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-2.5 text-sm text-[var(--ink)] focus:border-[var(--accent)] focus:outline-none"
                >
                  <option value="">Select…</option>
                  {(field.options ?? []).map((opt) => {
                    const o = typeof opt === 'string' ? { value: opt, label: opt } : opt;
                    return (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    );
                  })}
                </select>
              ) : (
                <input
                  type={field.type ?? 'text'}
                  required={field.required}
                  value={val}
                  placeholder={field.placeholder}
                  onChange={(e) => setVal(e.target.value)}
                  className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)] placeholder:text-[var(--subtle)] focus:border-[var(--accent)] focus:outline-none"
                />
              )}
              {field.hint ? <p className="mt-1 text-xs text-[var(--subtle)]">{field.hint}</p> : null}
            </div>
          );
        })}
      </form>
    </SlideOver>
  );
}
