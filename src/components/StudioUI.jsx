import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CaretDown, Question, X } from "@phosphor-icons/react";

const CLICK_HELP_OPEN_EVENT = "studio-click-help-open";
const CLICK_HELP_FOCUSABLE_SELECTOR = "a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex=\"-1\"])";

export function IconButton({ label, children, tone = "quiet", className = "", ...props }) {
  return (
    <button
      className={`icon-button ${tone} ${className}`}
      type="button"
      title={label}
      aria-label={label}
      {...props}
    >
      {children}
    </button>
  );
}

export function ClickHelp({ label, children, className = "" }) {
  const buttonRef = useRef(null);
  const popoverRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ top: 12, left: 12, width: 320, maxHeight: 360 });
  const helpId = useId();
  const accessibleLabel = String(label || "機能").endsWith("の説明")
    ? String(label || "機能の説明")
    : `${label || "機能"}の説明`;

  useEffect(() => {
    if (!open) return undefined;

    const reposition = () => {
      const button = buttonRef.current;
      if (!button) return;
      const rect = button.getBoundingClientRect();
      const panel = popoverRef.current;
      const viewportMargin = 12;
      const viewportWidth = document.documentElement?.clientWidth || window.innerWidth;
      const viewportHeight = document.documentElement?.clientHeight || window.innerHeight;
      const maxWidth = Math.min(320, Math.max(180, viewportWidth - viewportMargin * 2));
      const maxHeight = Math.min(360, Math.max(120, viewportHeight - viewportMargin * 2));
      const panelWidth = Math.min(panel?.offsetWidth || maxWidth, maxWidth);
      const panelHeight = panel?.offsetHeight || 120;
      const left = Math.min(
        Math.max(viewportMargin, rect.right - panelWidth),
        Math.max(viewportMargin, viewportWidth - panelWidth - viewportMargin),
      );
      let top = rect.bottom + 8;
      if (top + panelHeight > viewportHeight - viewportMargin) {
        top = rect.top - panelHeight - 8;
      }
      setPosition({
        top: Math.max(viewportMargin, top),
        left,
        width: maxWidth,
        maxHeight,
      });
    };
    const closeOnOutsidePointer = (event) => {
      if (buttonRef.current?.contains(event.target) || popoverRef.current?.contains(event.target)) return;
      setOpen(false);
    };
    const closeOnOutsideFocus = (event) => {
      if (buttonRef.current?.contains(event.target) || popoverRef.current?.contains(event.target)) return;
      setOpen(false);
    };
    const closeWhenAnotherHelpOpens = (event) => {
      if (event.detail !== helpId) setOpen(false);
    };
    const closeOnEscape = (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      buttonRef.current?.focus({ preventScroll: true });
    };
    const focusHelpContent = () => {
      const panel = popoverRef.current;
      if (!panel) return;
      const firstFocusable = panel.querySelector(CLICK_HELP_FOCUSABLE_SELECTOR);
      (firstFocusable || panel).focus({ preventScroll: true });
    };

    reposition();
    const focusTimer = window.setTimeout(focusHelpContent, 0);
    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("focusin", closeOnOutsideFocus);
    document.addEventListener("keydown", closeOnEscape, true);
    document.addEventListener(CLICK_HELP_OPEN_EVENT, closeWhenAnotherHelpOpens);
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("focusin", closeOnOutsideFocus);
      document.removeEventListener("keydown", closeOnEscape, true);
      document.removeEventListener(CLICK_HELP_OPEN_EVENT, closeWhenAnotherHelpOpens);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
      window.clearTimeout(focusTimer);
    };
  }, [helpId, open]);

  const handleHelpKeyDown = (event) => {
    if (event.key !== "Tab") return;
    const panel = popoverRef.current;
    if (!panel) return;
    const focusables = Array.from(panel.querySelectorAll(CLICK_HELP_FOCUSABLE_SELECTOR));
    const activeIndex = focusables.indexOf(document.activeElement);
    const atStart = activeIndex <= 0;
    const atEnd = activeIndex === focusables.length - 1;
    if (!focusables.length || (event.shiftKey ? atStart : atEnd)) {
      event.preventDefault();
      setOpen(false);
      buttonRef.current?.focus({ preventScroll: true });
    }
  };

  const popover = open && typeof document !== "undefined"
    ? createPortal(
      <div
        ref={popoverRef}
        id={helpId}
        className="click-help-popover"
        role="dialog"
        aria-label={accessibleLabel}
        tabIndex={-1}
        onKeyDown={handleHelpKeyDown}
        style={{ top: position.top, left: position.left, width: position.width, maxHeight: position.maxHeight }}
      >
        {children}
      </div>,
      document.body,
    )
    : null;

  return (
    <span className={`click-help ${className}`}>
      <button
        ref={buttonRef}
        type="button"
        className="click-help-button"
        aria-label={accessibleLabel}
        aria-expanded={open}
        aria-controls={helpId}
        aria-haspopup="dialog"
        onClick={(event) => {
          event.preventDefault();
          event.stopPropagation();
          if (open) {
            setOpen(false);
            return;
          }
          document.dispatchEvent(new CustomEvent(CLICK_HELP_OPEN_EVENT, { detail: helpId }));
          setOpen(true);
        }}
      >
        <Question size={15} weight="bold" aria-hidden="true" />
      </button>
      {popover}
    </span>
  );
}

export function Modal({ title, eyebrow, onClose, children, wide = false, scrollable = false }) {
  const modalId = useId();
  const dialog = useRef(null);
  const [previousFocus] = useState(() => document.activeElement);
  const focusable = () => [...(dialog.current?.querySelectorAll("button, a[href], input, select, textarea, summary, [tabindex]") || [])]
    .filter((element) => !element.disabled && element.tabIndex >= 0 && element.getClientRects().length);

  useEffect(() => {
    if (!dialog.current?.contains(document.activeElement)) focusable()[0]?.focus();
    return () => {
      if (previousFocus?.isConnected && document.activeElement === document.body) previousFocus.focus();
    };
  }, [previousFocus]);

  useEffect(() => {
    const closeOnEscape = (event) => {
      const dialogs = document.querySelectorAll("[data-studio-modal]");
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || document.body.classList.contains("studio-sorting")) return;
      if (dialogs[dialogs.length - 1] !== dialog.current) return;
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      } else if (event.key === "Tab") {
        const controls = focusable();
        const edge = event.shiftKey ? controls[0] : controls.at(-1);
        if (document.activeElement === edge || !dialog.current?.contains(document.activeElement)) {
          event.preventDefault();
          (event.shiftKey ? controls.at(-1) : controls[0])?.focus();
        }
      }
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [onClose]);

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={onClose}>
      <section
        ref={dialog}
        className={`modal-card ${wide ? "wide" : ""} ${scrollable ? "scrollable" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        data-studio-modal={modalId}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="modal-header">
          <div>
            {eyebrow && <span className="eyebrow">{eyebrow}</span>}
            <h2>{title}</h2>
          </div>
          <IconButton label="閉じる" onClick={onClose}><X size={21} /></IconButton>
        </header>
        <div className="modal-body">{children}</div>
      </section>
    </div>
  );
}

export function NameDialog({
  title,
  eyebrow = "NAME",
  description,
  label,
  value,
  onChange,
  onSubmit,
  onClose,
  submitLabel,
  busy = false,
  disabled = false,
  maxLength = 120,
  error = "",
}) {
  return (
    <Modal title={title} eyebrow={eyebrow} onClose={() => !busy && onClose()}>
      <form
        className="resource-name-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy && !disabled) onSubmit();
        }}
      >
        {description && <div className="resource-dialog-help"><ClickHelp label={`${title}の説明`}>{description}</ClickHelp></div>}
        <label>
          <span>{label}</span>
          <input
            autoFocus
            value={value}
            maxLength={maxLength}
            onChange={(event) => onChange(event.target.value)}
          />
        </label>
        {error && <p className="resource-dialog-error" role="alert">{error}</p>}
        <div className="modal-actions">
          <button className="secondary-button" type="button" onClick={onClose} disabled={busy}>キャンセル</button>
          <button className="primary-button" type="submit" disabled={busy || disabled}>{busy ? "処理中…" : submitLabel}</button>
        </div>
      </form>
    </Modal>
  );
}

export function ConfirmDialog({
  title,
  eyebrow = "CONFIRM",
  description,
  confirmLabel = "削除",
  onConfirm,
  onClose,
  busy = false,
  danger = true,
}) {
  return (
    <Modal title={title} eyebrow={eyebrow} onClose={() => !busy && onClose()}>
      <p className="resource-dialog-description">{description}</p>
      <div className="modal-actions">
        <button className="secondary-button" type="button" onClick={onClose} disabled={busy}>キャンセル</button>
        <button className={danger ? "danger-button" : "primary-button"} type="button" onClick={onConfirm} disabled={busy}>{busy ? "処理中…" : confirmLabel}</button>
      </div>
    </Modal>
  );
}

export function VoiceSelect({ voices, value, onChange, label, disabled = false, className = "" }) {
  const selected = voices.find((voice) => voice.id === value) || voices[0];
  return (
    <label className={`voice-select ${className}`}>
      <i style={{ backgroundColor: selected?.color }} aria-hidden="true" />
      <select value={selected?.id || ""} onChange={(event) => onChange(event.target.value)} aria-label={label} disabled={disabled}>
        {voices.map((voice) => <option key={voice.id} value={voice.id}>{voice.name}</option>)}
      </select>
      <CaretDown size={14} aria-hidden="true" />
    </label>
  );
}
