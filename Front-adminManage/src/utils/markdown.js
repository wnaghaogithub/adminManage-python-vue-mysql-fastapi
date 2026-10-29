/**
 * Markdown 渲染工具
 *
 * 用途：把 AI 返回的 Markdown 纯文本渲染成 HTML，供 v-html 展示。
 *
 * 数据流（关键认知）：
 *   DeepSeek 流式返回的每个 delta 都是「Markdown 语法的纯文本」（如 "## 标题"、"**加粗**"），
 *   前端拼成完整的 content 字符串后，浏览器并不认识 Markdown，只认 HTML。
 *   所以这里做一次「翻译」：
 *     Markdown 字符串 --markdown-it 切块--> token --markdown-it 渲染--> HTML 字符串
 *     --highlight.js--> 给代码块上色 --> v-html 塞进 DOM --> 浏览器渲染
 *
 * 注意：本模块被 AgentChat.vue（懒加载路由）引用，因此 highlight.js 主题 CSS 也会随
 * AI 助手页面按需加载，不进主包。
 */
import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js/lib/common' // 只引入常用语言，控制打包体积
import 'highlight.js/styles/github.css' // 代码高亮主题（浅色，配合白色聊天背景）

const md = new MarkdownIt({
  html: false, // 关闭原始 HTML 透传：模型返回的 <script>/<img onerror> 会被转义，防止 XSS
  linkify: true, // 把裸 URL 自动转成可点击链接
  breaks: true, // 单个换行也渲染成 <br>，和改版前 pre-wrap 的换行观感保持一致

  /**
   * 渲染代码块时回调：用 highlight.js 把代码字符串上色。
   * 返回值以 <pre 开头时，markdown-it 会直接采用（保留我们自定义的 class 结构）。
   */
  highlight(str, lang) {
    if (lang && hljs.getLanguage(lang)) {
      try {
        return (
          '<pre class="hljs"><code>' +
          hljs.highlight(str, { language: lang, ignoreIllegals: true }).value +
          '</code></pre>'
        )
      } catch (e) {
        // 高亮失败则落入下方统一转义输出，不中断整段渲染
      }
    }
    // 未标注语言 / 高亮失败：转义后原样输出，避免代码里的 < > & 被当成 HTML 解析
    return '<pre class="hljs"><code>' + md.utils.escapeHtml(str) + '</code></pre>'
  },
})

/**
 * 把 Markdown 文本渲染成 HTML 字符串。
 * 流式场景下 content 每个增量都在变，这里每次全量重渲染；markdown-it 解析很快，
 * 后台助手这类中等长度的回答没有性能压力。
 */
export function renderMarkdown(text) {
  if (!text) return ''
  return md.render(text)
}

export default md
