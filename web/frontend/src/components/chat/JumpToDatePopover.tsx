import React, { useEffect, useMemo, useState } from 'react';
import * as Popover from '@radix-ui/react-popover';
import { Calendar, ChevronLeft, ChevronRight, RotateCcw } from 'lucide-react';
import { apiGet } from '../../api/client';
import type { MessageCalendarResponse } from '../../types/api';

interface JumpToDatePopoverProps {
  talker: string;
  activeDate: string | null;
  onSelectDate: (dateStr: string | null) => void;
}

const WEEKDAYS = ['日', '一', '二', '三', '四', '五', '六'];

export const JumpToDatePopover: React.FC<JumpToDatePopoverProps> = ({
  talker,
  activeDate,
  onSelectDate,
}) => {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [calData, setCalData] = useState<MessageCalendarResponse | null>(null);
  const [viewYear, setViewYear] = useState(() => new Date().getFullYear());
  const [viewMonth, setViewMonth] = useState(() => new Date().getMonth() + 1); // 1..12

  useEffect(() => {
    if (!open || !talker) return;
    let cancelled = false;
    setLoading(true);
    (async () => {
      try {
        const res = await apiGet<MessageCalendarResponse>(
          `/api/messages/calendar?talker=${encodeURIComponent(talker)}`,
        );
        if (cancelled) return;
        setCalData(res);
        const pivot = activeDate || res.last_date;
        if (pivot && /^\d{4}-\d{2}-\d{2}$/.test(pivot)) {
          const [y, m] = pivot.split('-').map(Number);
          setViewYear(y);
          setViewMonth(m);
        }
      } catch {
        if (!cancelled) setCalData(null);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, talker, activeDate]);

  const cells = useMemo(() => {
    const firstWeekday = new Date(viewYear, viewMonth - 1, 1).getDay();
    const daysInMonth = new Date(viewYear, viewMonth, 0).getDate();
    const out: ({ day: number; dateStr: string; count: number } | null)[] = [];
    for (let i = 0; i < firstWeekday; i++) out.push(null);
    const datesMap = calData?.dates || {};
    for (let d = 1; d <= daysInMonth; d++) {
      const dateStr = `${viewYear}-${String(viewMonth).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      out.push({
        day: d,
        dateStr,
        count: datesMap[dateStr] || 0,
      });
    }
    return out;
  }, [calData, viewMonth, viewYear]);

  const stepMonth = (delta: number) => {
    let m = viewMonth + delta;
    let y = viewYear;
    if (m < 1) {
      m = 12;
      y -= 1;
    } else if (m > 12) {
      m = 1;
      y += 1;
    }
    setViewYear(y);
    setViewMonth(m);
  };

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger asChild>
        <button
          type="button"
          className={`icon-btn ${activeDate ? 'active' : ''}`}
          title={activeDate ? `当前定位日期: ${activeDate}` : '按日历定位聊天记录'}
          aria-label="跳转到指定日期"
        >
          <Calendar size={16} />
        </button>
      </Popover.Trigger>

      <Popover.Portal>
        <Popover.Content sideOffset={8} align="end" className="popover-surface calendar-popover">
          <div className="calendar-header">
            <button
              type="button"
              className="icon-btn"
              onClick={() => stepMonth(-1)}
              aria-label="上一月"
            >
              <ChevronLeft size={15} />
            </button>

            <div style={{ fontWeight: 650, fontSize: 13.5 }} className="tabular-nums">
              {viewYear} 年 {String(viewMonth).padStart(2, '0')} 月
            </div>

            <button
              type="button"
              className="icon-btn"
              onClick={() => stepMonth(1)}
              aria-label="下一月"
            >
              <ChevronRight size={15} />
            </button>
          </div>

          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              fontSize: 11,
              color: 'var(--text-tertiary)',
              marginBottom: 8,
            }}
          >
            <span>
              {loading
                ? '正在统计活跃日期...'
                : `共 ${calData?.total_days || 0} 个有记录日期`}
            </span>
            {activeDate ? (
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => {
                  onSelectDate(null);
                  setOpen(false);
                }}
              >
                <RotateCcw size={11} />
                <span>返回最新</span>
              </button>
            ) : null}
          </div>

          <div className="calendar-weekdays">
            {WEEKDAYS.map((w) => (
              <span key={w}>{w}</span>
            ))}
          </div>

          <div className="calendar-days-grid">
            {cells.map((cell, idx) => {
              if (!cell) return <div key={`empty-${idx}`} />;
              const hasMsgs = cell.count > 0;
              const isSelected = activeDate === cell.dateStr;
              return (
                <button
                  key={cell.dateStr}
                  type="button"
                  disabled={!hasMsgs}
                  className={`cal-day-btn ${!hasMsgs ? 'is-empty' : ''} ${isSelected ? 'is-selected' : ''}`}
                  title={hasMsgs ? `${cell.dateStr} · ${cell.count} 条消息` : `${cell.dateStr} 无消息`}
                  onClick={() => {
                    onSelectDate(cell.dateStr);
                    setOpen(false);
                  }}
                >
                  <span>{cell.day}</span>
                  {hasMsgs ? (
                    <span className="cal-day-count">
                      {cell.count > 999 ? '999+' : cell.count}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </div>

          {calData?.first_date && calData?.last_date ? (
            <div
              style={{
                marginTop: 10,
                paddingTop: 8,
                borderTop: '1px solid var(--border-subtle)',
                display: 'flex',
                justifyContent: 'space-between',
                gap: 6,
              }}
            >
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => {
                  onSelectDate(calData.first_date);
                  setOpen(false);
                }}
              >
                最早一天 ({calData.first_date.slice(5)})
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => {
                  onSelectDate(calData.last_date);
                  setOpen(false);
                }}
              >
                最近一天 ({calData.last_date.slice(5)})
              </button>
            </div>
          ) : null}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
};
