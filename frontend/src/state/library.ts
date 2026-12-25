// What the library page shows. Pure, so it can be tested.
import type { Documents } from '../ipc/contract.ts';

export type Sort = 'recent' | 'name' | 'type';
type Doc = Documents['documents'][number];

export function shown(documents: Doc[], search: string, sort: Sort): Doc[] {
  const want = search.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const found = documents.filter(d => want.every(w => `${d.name} ${d.source_name} ${d.file_type}`.toLowerCase().includes(w)));
  if (sort === 'recent') return found;
  const key = (d: Doc) => (sort === 'name' ? d.name : `${d.file_type} ${d.name}`);
  return [...found].sort((a, b) => key(a).localeCompare(key(b), undefined, { numeric: true }));
}

const TYPES: Record<string, string> = { pdf: 'PDF', docx: 'Word', doc: 'Word', xlsx: 'Excel', xls: 'Excel', pptx: 'PowerPoint', ppt: 'PowerPoint', csv: 'CSV', txt: 'Text', md: 'Markdown', html: 'Web page', htm: 'Web page', eml: 'Email', mbox: 'Mailbox', rtf: 'Rich text' };
export const typeName = (type: string) => TYPES[type.toLowerCase().replace(/^\./, '')] ?? type;
