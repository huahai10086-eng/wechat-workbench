import React from 'react';

/**
 * 微信内置标准行内表情渲染引擎
 *
 * 规则：
 * 1. 仅匹配微信官方中文 `[呲牙]` / 英文 `[Facepalm]` / 经典斜杠 `/::D` 表情代码；
 * 2. 对微信独有的代表性表情（如 `[捂脸]`、`[旺柴]`、`[破涕为笑]`、`[呲牙]`、`[憨笑]`、`[奸笑]`、
 *    `[社会社会]`、`[666]`、`[让我看看]`、`[苦涩]`、`[裂开]`、`[Emm]`、`[抱拳]`、`[红包]` 等）使用定制矢量图标；
 * 3. 其余微信官方表情渲染为清晰统一尺寸的行内 SVG 图标，`alt` 保留原始 `[表情名]` 以便复制粘贴不丢语义；
 * 4. 任何不在官方词表内的自定义括号文本（如 `[小程序]`、`[阶段一]`、`[图片]`）原样保留纯文本。
 */

function svgDataUri(innerSvg: string): string {
  const full = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36">${innerSvg}</svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(full)}`;
}

const FACE_BG =
  '<defs><radialGradient id="g" cx="38%" cy="30%" r="68%"><stop offset="0%" stop-color="#FFE970"/><stop offset="68%" stop-color="#FFC830"/><stop offset="100%" stop-color="#F2A413"/></radialGradient></defs><circle cx="18" cy="18" r="16" fill="url(#g)" stroke="#DC8E08" stroke-width="1"/>';

function glyphSvg(glyph: string): string {
  return svgDataUri(
    `<text x="18" y="27.5" font-size="27" text-anchor="middle" font-family="'Apple Color Emoji','Segoe UI Emoji',sans-serif">${glyph}</text>`,
  );
}

// 微信标志性专属手绘矢量表情（比普通 Unicode 更还原微信辨识度）
const CUSTOM_SVGS: Record<string, string> = {
  // [捂脸] 经典黄脸+单手捂眼+眼角笑泪+露齿笑
  捂脸: svgDataUri(
    `${FACE_BG}` +
      // 右侧微露弯眼与笑泪
      '<path d="M22.5 13.5c1.8-1.4 4.2-1.1 5.4.6" fill="none" stroke="#663C00" stroke-width="2" stroke-linecap="round"/>' +
      '<path d="M8.2 18.2c-1.8 1.5-2.8 3.6-1.8 5.1 1 1.4 3.2.8 4.3-1.2z" fill="#4FC3F7"/>' +
      '<path d="M28.5 17.5c1.8 1.6 2.6 3.7 1.5 5.1-1.1 1.3-3.2.6-4.1-1.4z" fill="#4FC3F7"/>' +
      // 露齿大笑嘴
      '<path d="M11.2 22.2c1.8 4.8 11.8 4.8 13.6 0z" fill="#663C00"/>' +
      '<path d="M12.2 22.4h11.6c-.5 1.7-2.2 2.4-5.8 2.4s-5.3-.7-5.8-2.4z" fill="#FFF"/>' +
      // 捂脸手掌
      '<path d="M8.5 16.5c1.2-5.5 6.8-8.8 12.6-7.6 1.5.3 2.1 1.7.9 2.5l-2.3 1.5 3.4-.6c1.4-.2 2.2 1.2 1.1 2.1l-3 1.8 2.6-.2c1.3 0 1.8 1.4.7 2.1-2.8 1.8-6.6 2.8-11 2.4-2.8-.3-5.4-1.8-5-4z" fill="#F8CE8A" stroke="#C58B3B" stroke-width="1.1" stroke-linejoin="round"/>',
  ),

  // [呲牙] 经典露八颗白牙大笑
  呲牙: svgDataUri(
    `${FACE_BG}` +
      '<path d="M9.5 13.8c1.4-2.3 4.4-2.3 5.8 0" fill="none" stroke="#663C00" stroke-width="2.2" stroke-linecap="round"/>' +
      '<path d="M20.7 13.8c1.4-2.3 4.4-2.3 5.8 0" fill="none" stroke="#663C00" stroke-width="2.2" stroke-linecap="round"/>' +
      '<path d="M8.8 19.5h18.4c-.6 6.4-4.6 9.5-9.2 9.5s-8.6-3.1-9.2-9.5z" fill="#FFF" stroke="#663C00" stroke-width="1.8" stroke-linejoin="round"/>' +
      '<line x1="10" y1="24" x2="26" y2="24" stroke="#663C00" stroke-width="1.3"/>' +
      '<line x1="14" y1="19.8" x2="14" y2="28.2" stroke="#663C00" stroke-width="1.2"/>' +
      '<line x1="18" y1="19.8" x2="18" y2="28.8" stroke="#663C00" stroke-width="1.2"/>' +
      '<line x1="22" y1="19.8" x2="22" y2="28.2" stroke="#663C00" stroke-width="1.2"/>',
  ),

  // [破涕为笑] 弯眼飙泪大笑
  破涕为笑: svgDataUri(
    `${FACE_BG}` +
      '<path d="M9.8 13.5c1.5-2.1 4.3-2.1 5.8 0" fill="none" stroke="#663C00" stroke-width="2.2" stroke-linecap="round"/>' +
      '<path d="M20.4 13.5c1.5-2.1 4.3-2.1 5.8 0" fill="none" stroke="#663C00" stroke-width="2.2" stroke-linecap="round"/>' +
      '<path d="M7.8 16.5c-2.5 1.8-3.8 4.4-2.4 6.2 1.3 1.7 4 .8 5.2-1.8z" fill="#38BDF8"/>' +
      '<path d="M28.2 16.5c2.5 1.8 3.8 4.4 2.4 6.2-1.3 1.7-4 .8-5.2-1.8z" fill="#38BDF8"/>' +
      '<path d="M10.2 20.2h15.6c-.8 5.8-4 8.4-7.8 8.4s-7-2.6-7.8-8.4z" fill="#7A2E0E" stroke="#663C00" stroke-width="1.5"/>' +
      '<path d="M11.2 20.5h13.6l-.6 2.5H11.8z" fill="#FFF"/>' +
      '<ellipse cx="18" cy="26.8" rx="4.2" ry="1.8" fill="#F87171"/>',
  ),

  // [旺柴] / [狗头] 经典斜眼柴犬头
  旺柴: svgDataUri(
    '<circle cx="18" cy="18.5" r="15.5" fill="#F4B350" stroke="#A16207" stroke-width="1.2"/>' +
      '<path d="M6.5 11.5L9.5 3.8l6.2 4.8z" fill="#E09632" stroke="#A16207" stroke-width="1.2" stroke-linejoin="round"/>' +
      '<path d="M29.5 11.5L26.5 3.8l-6.2 4.8z" fill="#E09632" stroke="#A16207" stroke-width="1.2" stroke-linejoin="round"/>' +
      '<path d="M8.5 20.5c0-5 4.2-7.5 9.5-7.5s9.5 2.5 9.5 7.5c0 6.5-4.2 11.5-9.5 11.5s-9.5-5-9.5-11.5z" fill="#FFF7E6"/>' +
      '<ellipse cx="13" cy="16.2" rx="2.9" ry="2.2" fill="#FFF" stroke="#451A03" stroke-width="1.2"/>' +
      '<circle cx="14.1" cy="16.2" r="1.35" fill="#1F2937"/>' +
      '<ellipse cx="23" cy="16.2" rx="2.9" ry="2.2" fill="#FFF" stroke="#451A03" stroke-width="1.2"/>' +
      '<circle cx="24.1" cy="16.2" r="1.35" fill="#1F2937"/>' +
      '<ellipse cx="18" cy="21.2" rx="2.2" ry="1.5" fill="#374151"/>' +
      '<path d="M13.5 24.5c1.6 1.8 3.4 1.8 4.5.2 1.1 1.6 2.9 1.6 4.5-.2" fill="none" stroke="#451A03" stroke-width="1.6" stroke-linecap="round"/>' +
      '<ellipse cx="10.2" cy="20.8" rx="2" ry="1.1" fill="#FCA5A5" opacity="0.75"/>' +
      '<ellipse cx="25.8" cy="20.8" rx="2" ry="1.1" fill="#FCA5A5" opacity="0.75"/>',
  ),

  // [憨笑] 红脸蛋弯眼憨厚笑
  憨笑: svgDataUri(
    `${FACE_BG}` +
      '<path d="M9.8 14c1.4-2.2 4.4-2.2 5.8 0" fill="none" stroke="#663C00" stroke-width="2.2" stroke-linecap="round"/>' +
      '<path d="M20.4 14c1.4-2.2 4.4-2.2 5.8 0" fill="none" stroke="#663C00" stroke-width="2.2" stroke-linecap="round"/>' +
      '<ellipse cx="9.2" cy="19.2" rx="2.8" ry="1.5" fill="#FB7185" opacity="0.6"/>' +
      '<ellipse cx="26.8" cy="19.2" rx="2.8" ry="1.5" fill="#FB7185" opacity="0.6"/>' +
      '<path d="M11.5 21h13c-.8 4.8-3.6 6.8-6.5 6.8s-5.7-2-6.5-6.8z" fill="#7A2E0E" stroke="#663C00" stroke-width="1.5"/>' +
      '<path d="M12.3 21.2h11.4l-.4 2.1H12.7z" fill="#FFF"/>',
  ),

  // [奸笑] 斜挑眉坏笑露齿
  奸笑: svgDataUri(
    `${FACE_BG}` +
      '<path d="M8.8 11.2l6.2 1.8M27.2 11.2L21 13" stroke="#663C00" stroke-width="2" stroke-linecap="round"/>' +
      '<ellipse cx="12.5" cy="15.6" rx="2.8" ry="1.8" fill="#FFF" stroke="#663C00" stroke-width="1.3"/>' +
      '<circle cx="13.5" cy="15.6" r="1.2" fill="#451A03"/>' +
      '<ellipse cx="23.5" cy="15.6" rx="2.8" ry="1.8" fill="#FFF" stroke="#663C00" stroke-width="1.3"/>' +
      '<circle cx="24.5" cy="15.6" r="1.2" fill="#451A03"/>' +
      '<path d="M10.2 21.5c3.5 4.8 13.5 4.2 16.2-1.2-4.2 1.5-11.8 1.8-16.2 1.2z" fill="#FFF" stroke="#663C00" stroke-width="1.6" stroke-linejoin="round"/>',
  ),

  // [吃瓜] 捧西瓜围观
  吃瓜: svgDataUri(
    `${FACE_BG}` +
      '<circle cx="13" cy="13.8" r="1.9" fill="#451A03"/>' +
      '<circle cx="23" cy="13.8" r="1.9" fill="#451A03"/>' +
      '<path d="M7.5 21.5h21c-.8 6.2-5 9.8-10.5 9.8S8.3 27.7 7.5 21.5z" fill="#16A34A" stroke="#14532D" stroke-width="1.4"/>' +
      '<path d="M9.3 21.5h17.4c-.7 4.6-4.1 7.3-8.7 7.3s-8-2.7-8.7-7.3z" fill="#EF4444"/>' +
      '<circle cx="14.5" cy="24.3" r="0.8" fill="#1F2937"/>' +
      '<circle cx="18" cy="25.2" r="0.8" fill="#1F2937"/>' +
      '<circle cx="21.5" cy="24.3" r="0.8" fill="#1F2937"/>',
  ),

  // [社会社会] 墨镜大金链/酷敬礼
  社会社会: svgDataUri(
    `${FACE_BG}` +
      '<rect x="6.8" y="12.2" width="9.8" height="5.6" rx="1.6" fill="#111827"/>' +
      '<rect x="19.4" y="12.2" width="9.8" height="5.6" rx="1.6" fill="#111827"/>' +
      '<line x1="16.6" y1="14.5" x2="19.4" y2="14.5" stroke="#111827" stroke-width="2"/>' +
      '<line x1="8.5" y1="13.8" x2="11.5" y2="13.8" stroke="#FFF" stroke-width="1.2" stroke-linecap="round"/>' +
      '<line x1="21.1" y1="13.8" x2="24.1" y2="13.8" stroke="#FFF" stroke-width="1.2" stroke-linecap="round"/>' +
      '<path d="M13 24.2c3.2 1.6 7.2 1.2 10-.8" fill="none" stroke="#663C00" stroke-width="2" stroke-linecap="round"/>',
  ),

  // [让我看看] 双手捂脸露一只眼偷看
  让我看看: svgDataUri(
    `${FACE_BG}` +
      '<circle cx="22.8" cy="15.2" r="2.6" fill="#FFF" stroke="#663C00" stroke-width="1.3"/>' +
      '<circle cx="23" cy="15.2" r="1.3" fill="#1F2937"/>' +
      '<path d="M6.5 22c1-7.5 4.8-11 9.5-10.2 1.4.2 1.6 2-.2 2.6l-2 .7c2.2.3 2.5 2.1.3 2.7-1.8.5 1.8 1.2.4 2.6-1.5 1.5-5.8 3.2-8 1.6z" fill="#F8CE8A" stroke="#C58B3B" stroke-width="1.1"/>' +
      '<path d="M15.5 24.8c1.6 1.2 3.8 1.2 5.4 0" fill="none" stroke="#663C00" stroke-width="1.8" stroke-linecap="round"/>',
  ),

  // [苦涩] 委屈含泪强颜笑
  苦涩: svgDataUri(
    `${FACE_BG}` +
      '<path d="M9.5 12.2l5.2-1.6M26.5 12.2l-5.2-1.6" stroke="#663C00" stroke-width="1.8" stroke-linecap="round"/>' +
      '<circle cx="13" cy="16" r="2.1" fill="#451A03"/>' +
      '<circle cx="23" cy="16" r="2.1" fill="#451A03"/>' +
      '<ellipse cx="13" cy="18.6" rx="2.6" ry="1.2" fill="#38BDF8"/>' +
      '<ellipse cx="23" cy="18.6" rx="2.6" ry="1.2" fill="#38BDF8"/>' +
      '<path d="M13.2 24.2c2.8 1.6 6.8 1.6 9.6 0" fill="none" stroke="#663C00" stroke-width="2" stroke-linecap="round"/>',
  ),

  // [裂开] 整张黄脸锯齿裂痕
  裂开: svgDataUri(
    `${FACE_BG}` +
      '<circle cx="12.2" cy="15.5" r="1.9" fill="#451A03"/>' +
      '<circle cx="23.8" cy="15.5" r="1.9" fill="#451A03"/>' +
      '<path d="M13.5 24.5h9" stroke="#663C00" stroke-width="2" stroke-linecap="round"/>' +
      '<path d="M18.5 2.5l-2.4 6.5 3.6 4.5-3.2 6.2 3.4 5.2-2.2 8.6" fill="none" stroke="#451A03" stroke-width="2.1" stroke-linejoin="round"/>',
  ),

  // [Emm] 斜嘴无语思考
  Emm: svgDataUri(
    `${FACE_BG}` +
      '<circle cx="13" cy="15" r="2" fill="#451A03"/>' +
      '<circle cx="23" cy="15" r="2" fill="#451A03"/>' +
      '<path d="M12.2 24.2c3-1.4 8.2.8 11.4-1.6" fill="none" stroke="#663C00" stroke-width="2.2" stroke-linecap="round"/>',
  ),

  // [666] 微信摇滚手势+666角标
  '666': svgDataUri(
    `${FACE_BG}` +
      '<path d="M9.8 14c1.3-2 4-2 5.3 0M20.9 14c1.3-2 4-2 5.3 0" fill="none" stroke="#663C00" stroke-width="2" stroke-linecap="round"/>' +
      '<path d="M13 22.2c2.2 2.5 7.8 2.5 10 0" fill="none" stroke="#663C00" stroke-width="2" stroke-linecap="round"/>' +
      '<rect x="13" y="24.5" width="20" height="9.5" rx="4.5" fill="#EF4444"/>' +
      '<text x="23" y="31.8" font-size="8.6" font-weight="800" fill="#FFF" text-anchor="middle" font-family="system-ui,sans-serif">666</text>',
  ),

  // [红包] 微信红底金扣利是封
  红包: svgDataUri(
    '<rect x="6" y="3" width="24" height="30" rx="4" fill="#E53935" stroke="#B71C1C" stroke-width="1.2"/>' +
      '<path d="M6 11c6.5 4.8 17.5 4.8 24 0" fill="none" stroke="#FFD54F" stroke-width="1.8"/>' +
      '<circle cx="18" cy="14.2" r="4.3" fill="#FFD54F" stroke="#F59E0B" stroke-width="1"/>' +
      '<text x="18" y="16.8" font-size="6.8" font-weight="700" fill="#B71C1C" text-anchor="middle" font-family="sans-serif">¥</text>',
  ),

  // [發] 麻将绿发财
  發: svgDataUri(
    '<rect x="5" y="3" width="26" height="30" rx="4.5" fill="#FFFDF7" stroke="#CBD5E1" stroke-width="1.5"/>' +
      '<text x="18" y="25.5" font-size="20" font-weight="800" fill="#15803D" text-anchor="middle" font-family="PingFang SC,STHeiti,sans-serif">發</text>',
  ),

  // [抱拳] 双手抱拳拱手礼
  抱拳: svgDataUri(
    `${FACE_BG}` +
      '<path d="M10.2 13.5c1.3-1.8 3.8-1.8 5.1 0M20.7 13.5c1.3-1.8 3.8-1.8 5.1 0" fill="none" stroke="#663C00" stroke-width="2" stroke-linecap="round"/>' +
      '<ellipse cx="18" cy="25.5" rx="7.5" ry="5.2" fill="#F8CE8A" stroke="#B45309" stroke-width="1.4"/>' +
      '<path d="M17.5 20.5v10" stroke="#B45309" stroke-width="1.4"/>',
  ),
};

// 完整微信官方中文表情表（标签 -> 图标 URI）
const CN_EMOJI_TABLE: Record<string, string> = {
  // 定制高辨识度微信表情
  捂脸: CUSTOM_SVGS['捂脸'],
  呲牙: CUSTOM_SVGS['呲牙'],
  破涕为笑: CUSTOM_SVGS['破涕为笑'],
  笑哭: CUSTOM_SVGS['破涕为笑'],
  旺柴: CUSTOM_SVGS['旺柴'],
  狗头: CUSTOM_SVGS['旺柴'],
  憨笑: CUSTOM_SVGS['憨笑'],
  奸笑: CUSTOM_SVGS['奸笑'],
  吃瓜: CUSTOM_SVGS['吃瓜'],
  社会社会: CUSTOM_SVGS['社会社会'],
  让我看看: CUSTOM_SVGS['让我看看'],
  苦涩: CUSTOM_SVGS['苦涩'],
  裂开: CUSTOM_SVGS['裂开'],
  Emm: CUSTOM_SVGS['Emm'],
  '666': CUSTOM_SVGS['666'],
  红包: CUSTOM_SVGS['红包'],
  發: CUSTOM_SVGS['發'],
  发: CUSTOM_SVGS['發'],
  抱拳: CUSTOM_SVGS['抱拳'],

  // 微信标准黄脸表情
  微笑: glyphSvg('🙂'),
  撇嘴: glyphSvg('😒'),
  色: glyphSvg('😍'),
  发呆: glyphSvg('😳'),
  得意: glyphSvg('😎'),
  流泪: glyphSvg('😢'),
  害羞: glyphSvg('☺️'),
  闭嘴: glyphSvg('🤐'),
  睡: glyphSvg('😴'),
  大哭: glyphSvg('😭'),
  尴尬: glyphSvg('😅'),
  发怒: glyphSvg('😠'),
  调皮: glyphSvg('😜'),
  惊讶: glyphSvg('😮'),
  难过: glyphSvg('🙁'),
  酷: glyphSvg('😎'),
  冷汗: glyphSvg('😰'),
  抓狂: glyphSvg('😩'),
  吐: glyphSvg('🤮'),
  偷笑: glyphSvg('🤭'),
  愉快: glyphSvg('😊'),
  白眼: glyphSvg('🙄'),
  翻白眼: glyphSvg('🙄'),
  傲慢: glyphSvg('😏'),
  饥饿: glyphSvg('🤤'),
  困: glyphSvg('😪'),
  惊恐: glyphSvg('😱'),
  流汗: glyphSvg('😓'),
  汗: glyphSvg('😓'),
  悠闲: glyphSvg('😌'),
  奋斗: glyphSvg('💪'),
  咒骂: glyphSvg('🤬'),
  疑问: glyphSvg('❓'),
  嘘: glyphSvg('🤫'),
  晕: glyphSvg('😵'),
  疯了: glyphSvg('🤯'),
  衰: glyphSvg('😩'),
  骷髅: glyphSvg('💀'),
  敲打: glyphSvg('🔨'),
  再见: glyphSvg('👋'),
  擦汗: glyphSvg('😥'),
  抠鼻: glyphSvg('🤥'),
  鼓掌: glyphSvg('👏'),
  糗大了: glyphSvg('😣'),
  囧: glyphSvg('😣'),
  坏笑: glyphSvg('😈'),
  左哼哼: glyphSvg('😤'),
  右哼哼: glyphSvg('😤'),
  哈欠: glyphSvg('🥱'),
  鄙视: glyphSvg('😒'),
  委屈: glyphSvg('🥺'),
  快哭了: glyphSvg('😢'),
  阴险: glyphSvg('😏'),
  亲亲: glyphSvg('😘'),
  吓: glyphSvg('😱'),
  可怜: glyphSvg('🥺'),
  笑脸: glyphSvg('😄'),
  生病: glyphSvg('😷'),
  脸红: glyphSvg('😊'),
  恐惧: glyphSvg('😨'),
  失望: glyphSvg('😞'),
  无语: glyphSvg('😑'),
  嘿哈: glyphSvg('😆'),
  机智: glyphSvg('🧐'),
  皱眉: glyphSvg('😟'),
  耶: glyphSvg('✌️'),
  加油: glyphSvg('💪'),
  加油必胜: glyphSvg('💪'),
  天啊: glyphSvg('😱'),
  哇: glyphSvg('🤩'),
  打脸: glyphSvg('🤦'),
  叹气: glyphSvg('😔'),
  好的: glyphSvg('👌'),
  合十: glyphSvg('🙏'),
  强: glyphSvg('👍'),
  弱: glyphSvg('👎'),
  握手: glyphSvg('🤝'),
  胜利: glyphSvg('✌️'),
  拳头: glyphSvg('✊'),
  勾引: glyphSvg('😉'),
  OK: glyphSvg('👌'),
  拥抱: glyphSvg('🤗'),
  转圈: glyphSvg('💃'),
  跳跳: glyphSvg('🕺'),
  发抖: glyphSvg('🥶'),
  怄火: glyphSvg('😡'),
  磕头: glyphSvg('🙇'),
  回头: glyphSvg('🙋'),
  激动: glyphSvg('🙌'),

  // 节庆与物品图标
  庆祝: glyphSvg('🎉'),
  烟花: glyphSvg('🎆'),
  爆竹: glyphSvg('🧨'),
  礼物: glyphSvg('🎁'),
  蛋糕: glyphSvg('🎂'),
  玫瑰: glyphSvg('🌹'),
  凋谢: glyphSvg('🥀'),
  嘴唇: glyphSvg('💋'),
  示爱: glyphSvg('💋'),
  爱心: glyphSvg('❤️'),
  心碎: glyphSvg('💔'),
  太阳: glyphSvg('☀️'),
  月亮: glyphSvg('🌙'),
  咖啡: glyphSvg('☕'),
  啤酒: glyphSvg('🍺'),
  西瓜: glyphSvg('🍉'),
  米饭: glyphSvg('🍚'),
  猪头: glyphSvg('🐷'),
  菜刀: glyphSvg('🔪'),
  炸弹: glyphSvg('💣'),
  便便: glyphSvg('💩'),
  闪电: glyphSvg('⚡'),
  月亮弯: glyphSvg('🌙'),
  福: glyphSvg('🧧'),
};

// 英文版微信客户端表情代码别名（如 `[Facepalm]`、`[Shocked]`、`[Wow]`）
const EN_ALIAS_TO_CN: Record<string, string> = {
  Smile: '微笑',
  Grimace: '撇嘴',
  Drool: '色',
  Scowl: '发呆',
  CoolGuy: '得意',
  Sob: '流泪',
  Shy: '害羞',
  Silent: '闭嘴',
  Sleep: '睡',
  Cry: '大哭',
  Awkward: '尴尬',
  Angry: '发怒',
  Tongue: '调皮',
  Grin: '呲牙',
  Surprise: '惊讶',
  Shocked: '惊讶',
  Frown: '难过',
  Blush: '脸红',
  Scream: '抓狂',
  Puke: '吐',
  Chuckle: '偷笑',
  Joyful: '愉快',
  Slight: '白眼',
  Smug: '傲慢',
  Drowsy: '困',
  Panic: '惊恐',
  Terror: '惊恐',
  Sweat: '流汗',
  Sweats: '擦汗',
  Laugh: '憨笑',
  Commando: '奋斗',
  Determined: '奋斗',
  Scold: '咒骂',
  Doubt: '疑问',
  Shhh: '嘘',
  Dizzy: '晕',
  Toasted: '衰',
  Skull: '骷髅',
  Hammer: '敲打',
  Bye: '再见',
  Relief: '擦汗',
  PickNose: '抠鼻',
  Clap: '鼓掌',
  Trick: '坏笑',
  BahL: '左哼哼',
  BahR: '右哼哼',
  Yawn: '哈欠',
  PoohPooh: '鄙视',
  Shrunken: '委屈',
  TearingUp: '快哭了',
  Sly: '阴险',
  Kiss: '亲亲',
  Whimper: '可怜',
  Happy: '笑脸',
  Sick: '生病',
  Flushed: '脸红',
  Lol: '破涕为笑',
  Facepalm: '捂脸',
  Hey: '嘿哈',
  Smart: '机智',
  Concerned: '皱眉',
  Yeah: '耶',
  Packet: '红包',
  RedPacket: '红包',
  GoForIt: '加油',
  Onlooker: '吃瓜',
  Doge: '旺柴',
  Respect: '社会社会',
  LetMeSee: '让我看看',
  Sigh: '叹气',
  Hurt: '苦涩',
  Broken: '裂开',
  Boring: '翻白眼',
  Awesome: '666',
  Wow: '哇',
  OMG: '天啊',
  Slap: '打脸',
  Worship: '合十',
  Salute: '抱拳',
  ThumbsUp: '强',
  ThumbsDown: '弱',
  Shake: '握手',
  Peace: '胜利',
  Fist: '拳头',
  Beckon: '勾引',
  OK: 'OK',
  Party: '庆祝',
  Fireworks: '烟花',
  Firecracker: '爆竹',
  Gift: '礼物',
  Cake: '蛋糕',
  Rose: '玫瑰',
  Wilt: '凋谢',
  Lips: '嘴唇',
  Heart: '爱心',
  BrokenHeart: '心碎',
  Sun: '太阳',
  Moon: '月亮',
  Hug: '拥抱',
  Coffee: '咖啡',
  Beer: '啤酒',
  Watermelon: '西瓜',
  Pig: '猪头',
  Cleaver: '菜刀',
  Bomb: '炸弹',
  Poop: '便便',
  Rich: '發',
  Emm: 'Emm',
};

// 经典微信斜杠表情码（如 `/::D` -> `[呲牙]`）
const SLASH_CODE_TO_CN: Record<string, string> = {
  '/::)': '微笑',
  '/::~': '撇嘴',
  '/::B': '色',
  '/::|': '发呆',
  '/:8-)': '得意',
  '/::<': '流泪',
  '/::$': '害羞',
  '/::X': '闭嘴',
  '/::Z': '睡',
  "/::'(": '大哭',
  '/::-|': '尴尬',
  '/::@': '发怒',
  '/::P': '调皮',
  '/::D': '呲牙',
  '/::O': '惊讶',
  '/::(': '难过',
  '/:--b': '冷汗',
  '/::Q': '抓狂',
  '/::T': '吐',
  '/:,@P': '偷笑',
  '/:,@-D': '愉快',
  '/::d': '白眼',
  '/:,@o': '傲慢',
  '/:|-)': '困',
  '/:!': '惊恐',
  '/::L': '流汗',
  '/::>': '憨笑',
  '/::,@': '悠闲',
  '/:,@f': '奋斗',
  '/::-S': '咒骂',
  '/:?': '疑问',
  '/:,@x': '嘘',
  '/:,@@': '晕',
  '/:,@!': '衰',
  '/:!!!': '骷髅',
  '/:xx': '敲打',
  '/:bye': '再见',
  '/:wipe': '擦汗',
  '/:dig': '抠鼻',
  '/:handclap': '鼓掌',
  '/:B-)': '坏笑',
  '/:<@': '左哼哼',
  '/:@>': '右哼哼',
  '/::-O': '哈欠',
  '/:>-|': '鄙视',
  '/:P-(': '委屈',
  "/::'|": '快哭了',
  '/:X-)': '阴险',
  '/::*': '亲亲',
  '/:8*': '可怜',
  '/:pd': '菜刀',
  '/:<W>': '西瓜',
  '/:beer': '啤酒',
  '/:coffee': '咖啡',
  '/:pig': '猪头',
  '/:rose': '玫瑰',
  '/:fade': '凋谢',
  '/:showlove': '嘴唇',
  '/:heart': '爱心',
  '/:break': '心碎',
  '/:cake': '蛋糕',
  '/:bome': '炸弹',
  '/:shit': '便便',
  '/:moon': '月亮',
  '/:sun': '太阳',
  '/:hug': '拥抱',
  '/:strong': '强',
  '/:weak': '弱',
  '/:share': '握手',
  '/:v': '胜利',
  '/:@)': '抱拳',
  '/:jj': '勾引',
  '/:@@': '拳头',
  '/:ok': 'OK',
};

export interface ResolvedWeChatEmoji {
  token: string;
  label: string;
  src: string;
}

const TOKEN_LOOKUP: Map<string, ResolvedWeChatEmoji> = (() => {
  const map = new Map<string, ResolvedWeChatEmoji>();
  for (const [cn, src] of Object.entries(CN_EMOJI_TABLE)) {
    const tok = `[${cn}]`;
    map.set(tok, { token: tok, label: cn, src });
  }
  for (const [en, cn] of Object.entries(EN_ALIAS_TO_CN)) {
    const src = CN_EMOJI_TABLE[cn];
    if (src) {
      const tok = `[${en}]`;
      map.set(tok, { token: tok, label: cn, src });
    }
  }
  for (const [slash, cn] of Object.entries(SLASH_CODE_TO_CN)) {
    const src = CN_EMOJI_TABLE[cn];
    if (src) {
      map.set(slash, { token: slash, label: cn, src });
    }
  }
  return map;
})();

const SLASH_ALTERNATIVES = Object.keys(SLASH_CODE_TO_CN)
  .sort((a, b) => b.length - a.length)
  .map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  .join('|');

const RICH_TOKEN_RE = new RegExp(
  `(https?:\\/\\/[^\\s<]+|\\[[^\\[\\]\\s]{1,16}\\]|${SLASH_ALTERNATIVES})`,
  'g',
);

export function resolveWeChatEmojiToken(token: string): ResolvedWeChatEmoji | undefined {
  return TOKEN_LOOKUP.get(token);
}

export function renderWeChatRichText(text?: string | null): React.ReactNode {
  if (!text) return null;
  const parts = text.split(RICH_TOKEN_RE);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (/^https?:\/\//.test(part)) {
      return (
        <a
          key={idx}
          href={part}
          target="_blank"
          rel="noreferrer"
          style={{ color: 'var(--accent)', textDecoration: 'underline' }}
        >
          {part}
        </a>
      );
    }
    const emoji = TOKEN_LOOKUP.get(part);
    if (emoji) {
      return (
        <img
          key={idx}
          src={emoji.src}
          alt={emoji.token}
          title={emoji.label}
          className="wx-inline-emoji"
          draggable={false}
        />
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}
