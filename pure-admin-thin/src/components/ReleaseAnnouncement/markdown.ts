import { config, type ToolbarNames } from "md-editor-v3";

// 只配置公告实例，不改变全流程指南等现有 Markdown 页面。
config({
  markdownItConfig(md, { editorId }) {
    if (!editorId.startsWith("announcement-")) return;
    md.set({ html: false });
    const renderLink = md.renderer.rules.link_open;
    md.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
      tokens[index].attrSet("target", "_blank");
      tokens[index].attrSet("rel", "noopener noreferrer");
      return renderLink
        ? renderLink(tokens, index, options, env, renderer)
        : renderer.renderToken(tokens, index, options);
    };
  }
});

// STYLE §5.7：移除依赖 CDN 的工具，图片选择使用公告自己的上传按钮。
export const announcementToolbars: ToolbarNames[] = [
  "bold",
  "italic",
  "title",
  "quote",
  "unorderedList",
  "orderedList",
  "-",
  "link",
  "image",
  "table",
  "codeRow",
  "-",
  "revoke",
  "next",
  "=",
  "preview"
];

export const announcementTemplate = `用一句话说明本次更新带来的变化。

## 新增功能
- 功能名称：能帮助你完成什么，从哪里进入。

## 体验优化
- 说明改进后的使用方式。

## 问题修复
- 说明修复的问题及影响范围。

## 使用说明
1. 打开对应页面。
2. 按新的操作方式使用，可在这里粘贴截图。
`;
