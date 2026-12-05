import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderWeChatRichText, resolveWeChatEmojiToken } from '../utils/wechatEmojis';

describe('WeChat inline expressions & rich text', () => {
  it('resolves built-in Chinese, English, and classic slash WeChat expressions', () => {
    expect(resolveWeChatEmojiToken('[捂脸]')?.label).toBe('捂脸');
    expect(resolveWeChatEmojiToken('[呲牙]')?.label).toBe('呲牙');
    expect(resolveWeChatEmojiToken('[庆祝]')?.label).toBe('庆祝');
    expect(resolveWeChatEmojiToken('[旺柴]')?.label).toBe('旺柴');
    expect(resolveWeChatEmojiToken('[破涕为笑]')?.label).toBe('破涕为笑');
    expect(resolveWeChatEmojiToken('[Facepalm]')?.label).toBe('捂脸');
    expect(resolveWeChatEmojiToken('[Shocked]')?.label).toBe('惊讶');
    expect(resolveWeChatEmojiToken('/::D')?.label).toBe('呲牙');
  });

  it('leaves unknown custom bracket tokens as plain text while rendering known expressions as inline images', () => {
    render(
      <div data-testid="bubble">
        {renderWeChatRichText('收到[捂脸] [阶段一] [小程序] 太棒了[庆祝] https://example.com')}
      </div>,
    );

    const bubble = screen.getByTestId('bubble');
    const imgs = bubble.querySelectorAll('img.wx-inline-emoji');
    expect(imgs.length).toBe(2);
    expect(imgs[0].getAttribute('alt')).toBe('[捂脸]');
    expect(imgs[1].getAttribute('alt')).toBe('[庆祝]');
    expect(bubble.textContent).toContain('[阶段一]');
    expect(bubble.textContent).toContain('[小程序]');

    const link = bubble.querySelector('a');
    expect(link?.getAttribute('href')).toBe('https://example.com');
  });
});
