import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const remarkPlugins = [remarkGfm];
const components: Components = {
  a: ({ children, href, title }) => (
    <a href={href} title={title} target={href?.startsWith("#") ? undefined : "_blank"} rel="noopener noreferrer">
      {children}
    </a>
  ),
  pre: ({ children }) => (
    <pre tabIndex={0} aria-label="代码块，可横向滚动">{children}</pre>
  ),
  table: ({ children }) => (
    <div className="message-table-scroll" role="region" aria-label="表格，可横向滚动" tabIndex={0}>
      <table>{children}</table>
    </div>
  ),
};

export function MessageMarkdown({ content }: { content: string }) {
  return (
    <div className="message-markdown">
      <Markdown remarkPlugins={remarkPlugins} components={components} skipHtml>
        {content}
      </Markdown>
    </div>
  );
}
