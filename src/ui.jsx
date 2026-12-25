export function cx(...values) {
  return values.filter(Boolean).join(" ");
}

const iconPaths = {
  message: <><path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4z" /><path d="M8 9h8M8 13h5" /></>,
  file: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6M8 13h8M8 17h6" /></>,
  settings: <><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.88l.06.06-2.83 2.83-.06-.06a1.7 1.7 0 0 0-1.88-.34 1.7 1.7 0 0 0-1.03 1.56V21h-4v-.08A1.7 1.7 0 0 0 8.94 19.4a1.7 1.7 0 0 0-1.88.34l-.06.06-2.83-2.83.06-.06A1.7 1.7 0 0 0 4.6 15 1.7 1.7 0 0 0 3.08 14H3v-4h.08A1.7 1.7 0 0 0 4.6 8.94a1.7 1.7 0 0 0-.34-1.88L4.2 7l2.83-2.83.06.06A1.7 1.7 0 0 0 9 4.6 1.7 1.7 0 0 0 10 3.08V3h4v.08A1.7 1.7 0 0 0 15.06 4.6a1.7 1.7 0 0 0 1.88-.34L17 4.2 19.8 7l-.06.06a1.7 1.7 0 0 0-.34 1.88A1.7 1.7 0 0 0 20.92 10H21v4h-.08A1.7 1.7 0 0 0 19.4 15z" /></>,
  sync: <><path d="M20 7h-5V2" /><path d="M20 7a8 8 0 0 0-14.9-3M4 17h5v5" /><path d="M4 17a8 8 0 0 0 14.9 3" /></>,
  folder: <path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />,
  search: <><circle cx="11" cy="11" r="7" /><path d="m20 20-4-4" /></>,
  refresh: <><path d="M20 11a8 8 0 0 0-14.9-4L3 10" /><path d="M3 5v5h5M4 13a8 8 0 0 0 14.9 4L21 14" /><path d="M21 19v-5h-5" /></>,
  upload: <><path d="M12 16V3m0 0L7 8m5-5 5 5" /><path d="M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  database: <><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" /></>,
  trash: <><path d="M3 6h18M10 11v6M14 11v6" /><path d="M5 6l1 15h12l1-15M9 6V3h6v3" /></>,
  save: <><path d="M5 3h12l4 4v14H3V3z" /><path d="M7 3v6h9V3M7 21v-8h10v8" /></>,
  check: <><circle cx="12" cy="12" r="9" /><path d="m8 12 3 3 5-6" /></>,
  x: <path d="m6 6 12 12M18 6 6 18" />,
  chevron: <path d="m7 10 5 5 5-5" />,
  external: <><path d="M14 3h7v7M10 14 21 3" /><path d="M21 14v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h6" /></>,
};

export function Icon({ name, size = 18, className = "" }) {
  return (
    <svg
      className={cx("icon", className)}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {iconPaths[name] || iconPaths.file}
    </svg>
  );
}

export function Button({ variant = "primary", size = "md", className = "", type = "button", children, ...props }) {
  return (
    <button type={type} className={cx("button", `button-${variant}`, `button-${size}`, className)} {...props}>
      {children}
    </button>
  );
}

export function Card({ children, className = "" }) {
  return <section className={cx("card", className)}>{children}</section>;
}

export function Heading({ step, title, description }) {
  return (
    <div className="section-heading">
      <span className="step-number">{step}</span>
      <div>
        <h2>{title}</h2>
        <p>{description}</p>
      </div>
    </div>
  );
}

export function Field({ label, htmlFor, children, className = "" }) {
  return (
    <div className={cx("field", className)}>
      <label htmlFor={htmlFor}>{label}</label>
      {children}
    </div>
  );
}

export function StatusMessage({ children, error = false }) {
  if (!children) return null;
  return <p className={cx("status-message", error && "status-error")} aria-live="polite">{children}</p>;
}

export function SelectChevron() {
  return <Icon name="chevron" size={16} className="select-chevron" />;
}
