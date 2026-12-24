/**
 * BigRobot display names for installed extensions.
 *
 * The upstream plugin packages ship long English/verbose labels (e.g.
 * "BigRobot Persona", "Local Agent"). The sidebar and extension cards use
 * these concise Chinese names so the console reads like one product.
 */
const BIGROBOT_PLUGIN_LABELS: Record<string, string> = {
  'badhope/bigrobot-guard': '群聊护栏',
  'badhope/bigrobot-actions': '动作风控',
  'badhope/bigrobot-webguard': '安全联网',
  'badhope/bigrobot-emotes': '表情梗图',
  'badhope/bigrobot-persona': '角色人设',
  'langbot-team/LocalAgent': '内置智能体',
  'langbot-team/LangRAG': 'LangRAG 知识库',
  'langbot-team/GeneralParsers': '通用文档解析',
  'langbot-team/LongTermMemory': '长期记忆插件',
};

export function getPluginDisplayName(
  author: string,
  name: string,
  fallback?: string,
): string {
  return BIGROBOT_PLUGIN_LABELS[`${author}/${name}`] || fallback || name;
}

export function getPluginDisplayNameById(id: string, fallback?: string): string {
  return BIGROBOT_PLUGIN_LABELS[id] || fallback || id;
}

const BIGROBOT_PLUGIN_DESCRIPTIONS: Record<string, string> = {
  'langbot-team/LocalAgent':
    'BigRobot 内置智能体：支持主模型与备用模型、工具调用、知识库检索和长期记忆。',
  'langbot-team/LangRAG':
    '默认使用全文检索查找文档内容，可按需开启向量或混合检索，并查看召回效果。',
  'langbot-team/LongTermMemory':
    '为群聊和私聊提供跨会话的长期记忆，支持记忆写入、检索与记忆库管理。',
  'langbot-team/GeneralParsers':
    '通用文档解析：可从 PDF、Word、Markdown、HTML、TXT 和图片中提取文本并写入知识库。',
};

export function getPluginDisplayDescription(
  author: string,
  name: string,
  fallback?: string,
): string {
  return BIGROBOT_PLUGIN_DESCRIPTIONS[`${author}/${name}`] || fallback || '';
}

/** Friendly label for a runner option coming from an installed plugin. */
export function getRunnerDisplayLabel(optionName: string, fallback?: string): string {
  if (optionName.includes('langbot-team/LocalAgent')) return '内置智能体';
  return fallback || optionName;
}

export function getRunnerDisplayDescription(
  pluginId: string | null,
  fallback?: string,
): string {
  if (pluginId) {
    const matched = Object.entries(BIGROBOT_PLUGIN_DESCRIPTIONS).find(
      ([key]) => pluginId === key || pluginId.includes(key),
    );
    if (matched) return matched[1];
  }
  return fallback || '';
}

const BIGROBOT_PLUGIN_PAGE_LABELS: Record<string, string> = {
  'langbot-team/GeneralParsers/observability': '解析器观测',
  'langbot-team/LongTermMemory/memory_console': '记忆控制台',
  'langbot-team/LangRAG/observability': '知识库观测',
};

export function getPluginPageDisplayName(
  author: string,
  name: string,
  pageId: string,
  fallback?: string,
): string {
  return (
    BIGROBOT_PLUGIN_PAGE_LABELS[`${author}/${name}/${pageId}`] ||
    fallback ||
    pageId
  );
}