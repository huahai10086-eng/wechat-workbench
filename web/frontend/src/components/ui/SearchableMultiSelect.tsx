import React, { useMemo, useState } from 'react';
import { Check, Search, X } from 'lucide-react';
import type { SessionItem } from '../../types/api';
import { Avatar } from './Avatar';

interface SearchableMultiSelectProps {
  items: SessionItem[];
  selected: string[];
  onChange: (next: string[]) => void;
  height?: number;
  placeholder?: string;
  allowTypeFilter?: boolean;
}

export const SearchableMultiSelect: React.FC<SearchableMultiSelectProps> = ({
  items,
  selected,
  onChange,
  height = 200,
  placeholder = '搜索联系人或群聊名称...',
  allowTypeFilter = true,
}) => {
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState<'all' | 'private' | 'group'>('all');

  const selectedSet = useMemo(() => new Set(selected), [selected]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((it) => {
      if (it.is_biz_folder) return false;
      if (kind === 'private' && (it.is_chatroom || it.biz_type || it.username.startsWith('gh_')))
        return false;
      if (kind === 'group' && !it.is_chatroom) return false;
      if (!q) return true;
      return (
        it.display_name.toLowerCase().includes(q) ||
        it.username.toLowerCase().includes(q)
      );
    });
  }, [items, kind, query]);

  const toggleItem = (username: string) => {
    if (selectedSet.has(username)) {
      onChange(selected.filter((x) => x !== username));
    } else {
      onChange([...selected, username]);
    }
  };

  const selectAllVisible = () => {
    const merged = Array.from(
      new Set([...selected, ...filtered.slice(0, 30).map((f) => f.username)]),
    );
    onChange(merged);
  };

  return (
    <div
      style={{
        border: '1px solid var(--border-default)',
        borderRadius: 'var(--radius-md)',
        background: 'var(--bg-card)',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          padding: '8px 10px',
          borderBottom: '1px solid var(--border-subtle)',
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          flexWrap: 'wrap',
          background: 'var(--bg-subtle)',
        }}
      >
        <div className="search-box-wrap" style={{ minWidth: 160 }}>
          <span className="search-box-icon">
            <Search size={13} />
          </span>
          <input
            type="text"
            className="search-box-input"
            style={{ height: 27, fontSize: 12 }}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={placeholder}
          />
          {query ? (
            <button
              type="button"
              className="search-box-clear"
              onClick={() => setQuery('')}
              aria-label="清空"
            >
              <X size={12} />
            </button>
          ) : null}
        </div>

        {allowTypeFilter ? (
          <div style={{ display: 'flex', gap: 3 }}>
            {(['all', 'private', 'group'] as const).map((k) => (
              <button
                key={k}
                type="button"
                className={`btn btn-xs ${kind === k ? 'btn-primary' : 'btn-ghost'}`}
                onClick={() => setKind(k)}
              >
                {k === 'all' ? '全部' : k === 'private' ? '私聊' : '群聊'}
              </button>
            ))}
          </div>
        ) : null}

        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{ fontSize: 11.5, color: 'var(--text-tertiary)' }} className="tabular-nums">
            已选 {selected.length} 项
          </span>
          <button type="button" className="btn btn-ghost btn-xs" onClick={selectAllVisible}>
            全选可见
          </button>
          {selected.length > 0 ? (
            <button type="button" className="btn btn-ghost btn-xs" onClick={() => onChange([])}>
              清空
            </button>
          ) : null}
        </div>
      </div>

      <div style={{ maxHeight: height, overflowY: 'auto', padding: 4 }}>
        {filtered.length === 0 ? (
          <div style={{ padding: 20, textAlign: 'center', color: 'var(--text-tertiary)', fontSize: 12 }}>
            无匹配会话
          </div>
        ) : (
          filtered.slice(0, 180).map((it) => {
            const checked = selectedSet.has(it.username);
            return (
              <div
                key={it.username}
                role="checkbox"
                aria-checked={checked}
                tabIndex={0}
                onClick={() => toggleItem(it.username)}
                onKeyDown={(e) => {
                  if (e.key === ' ' || e.key === 'Enter') {
                    e.preventDefault();
                    toggleItem(it.username);
                  }
                }}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 9,
                  padding: '6px 8px',
                  borderRadius: 6,
                  cursor: 'pointer',
                  background: checked ? 'var(--accent-soft)' : 'transparent',
                }}
              >
                <span
                  style={{
                    width: 16,
                    height: 16,
                    borderRadius: 4,
                    border: `1.5px solid ${checked ? 'var(--accent)' : 'var(--border-strong)'}`,
                    background: checked ? 'var(--accent)' : 'transparent',
                    color: '#fff',
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    flexShrink: 0,
                  }}
                >
                  {checked ? <Check size={11} strokeWidth={2.8} /> : null}
                </span>
                <Avatar name={it.display_name} url={it.avatar_url} size={24} />
                <span
                  style={{
                    flex: 1,
                    fontSize: 12.5,
                    whiteSpace: 'nowrap',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    fontWeight: checked ? 600 : 400,
                  }}
                >
                  {it.display_name}
                </span>
                <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                  {it.is_chatroom ? '群聊' : '单聊'}
                </span>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
