// Line icons of the screens; every one is decoration next to words, never the only carrier of meaning (12.G5).

const line = { fill: "none", strokeLinecap: "round", strokeLinejoin: "round" } as const;

export const Globe = () => (
  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" stroke="#93C5FD" strokeWidth="1.7" {...line}>
    <circle cx="12" cy="12" r="9" /><path d="M3 12h18" /><path d="M12 3a14 14 0 0 1 0 18a14 14 0 0 1 0-18z" />
  </svg>
);

export const Chevron = ({ open }: { open: boolean }) => (
  <svg aria-hidden="true" className={open ? "mui lat" : "mui"} width="14" height="14" viewBox="0 0 24 24"
    stroke="#94A3B8" strokeWidth="2" {...line}>
    <polyline points="6 9 12 15 18 9" />
  </svg>
);

export const Check = () => (
  <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" stroke="#93C5FD" strokeWidth="2.2" {...line}
    style={{ flex: "none" }}>
    <polyline points="5 12 10 17 19 7" />
  </svg>
);

export const Shuffle = () => (
  <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" stroke="#93C5FD" strokeWidth="2" {...line}
    style={{ flex: "none" }}>
    <polyline points="16 3 21 3 21 8" /><line x1="4" y1="20" x2="21" y2="3" />
    <polyline points="21 16 21 21 16 21" /><line x1="15" y1="15" x2="21" y2="21" /><line x1="4" y1="4" x2="9" y2="9" />
  </svg>
);

export const Minus = () => (
  <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.2" {...line}>
    <path d="M6 12h12" />
  </svg>
);

export const Plus = () => (
  <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.2" {...line}>
    <path d="M6 12h12" /><path d="M12 6v12" />
  </svg>
);

export const Lock = () => (
  <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" {...line}
    style={{ flex: "none" }}>
    <rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" />
  </svg>
);

export const Rebuild = () => (
  <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" stroke="#93C5FD" strokeWidth="2" {...line}>
    <path d="M21 12a9 9 0 1 1-2.64-6.36" /><polyline points="21 3 21 9 15 9" />
  </svg>
);

export const Board = () => (
  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" stroke="#93C5FD" strokeWidth="1.7" {...line}>
    <rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="5" rx="1.5" />
    <rect x="14" y="12" width="7" height="9" rx="1.5" /><rect x="3" y="16" width="7" height="5" rx="1.5" />
  </svg>
);

export const Bolt = ({ color = "#F87171", size = 18 }: { color?: string; size?: number }) => (
  <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" stroke={color}
    strokeWidth={size > 14 ? 1.7 : 2} {...line} style={{ flex: "none" }}>
    <polygon points="13 2 4 14 11 14 10 22 20 9 13 9 13 2" />
  </svg>
);

export const Close = () => (
  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" {...line}>
    <path d="M6 6l12 12M18 6L6 18" />
  </svg>
);

export const Play = () => (
  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
    <path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z" />
  </svg>
);

export const Pause = () => (
  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
    <rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" />
  </svg>
);
