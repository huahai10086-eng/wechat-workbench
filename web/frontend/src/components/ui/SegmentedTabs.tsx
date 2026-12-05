import React from 'react';
import { motion } from 'motion/react';

export interface SegTabOption<T extends string = string> {
  value: T;
  label: string;
  badge?: string | number;
}

interface SegmentedTabsProps<T extends string = string> {
  id: string;
  options: SegTabOption<T>[];
  value: T;
  onChange: (val: T) => void;
  ariaLabel?: string;
}

export function SegmentedTabs<T extends string = string>({
  id,
  options,
  value,
  onChange,
  ariaLabel,
}: SegmentedTabsProps<T>) {
  return (
    <div className="seg-control" role="tablist" aria-label={ariaLabel}>
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            role="tab"
            aria-selected={active}
            className={`seg-item ${active ? 'active' : ''}`}
            onClick={() => onChange(opt.value)}
          >
            {active ? (
              <motion.span
                layoutId={`seg-pill-${id}`}
                className="seg-pill-bg"
                transition={{ type: 'spring', stiffness: 460, damping: 36 }}
              />
            ) : null}
            <span>{opt.label}</span>
            {opt.badge !== undefined && opt.badge !== '' ? (
              <span
                className="tabular-nums"
                style={{ fontSize: 10.5, opacity: 0.72, fontWeight: 600 }}
              >
                {opt.badge}
              </span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
