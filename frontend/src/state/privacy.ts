// What leaves this computer, from what the service and the window report. The top bar stays a small lock while nothing
// does; words appear only when something will.
export interface Outward { lookup: boolean; mail: boolean; askingMail: boolean; remoteModel: boolean }

/** Words for the top bar, or '' for the lock alone. */
export function outwardLabel({ lookup, askingMail, remoteModel }: Outward): string {
  return remoteModel ? 'Remote model' : lookup ? 'Internet on' : askingMail ? 'Using Gmail' : '';
}

/** The whole of it, in sentences: the lock's name and tooltip, and the line in Privacy settings. */
export function outwardDetail({ lookup, mail, remoteModel }: Outward): string {
  if (remoteModel) return 'The model runs on another computer, so your questions and the passages used to answer them are sent to it.';
  if (lookup) return `Internet lookup is on: live questions are sent to search engines. Your documents are not.${mail ? ' Questions asked of Gmail are searched at Google.' : ''}`;
  return mail ? 'Gmail is connected: a question asked of it is searched at Google. Everything else stays on this computer.' : 'Internet lookup is off. Nothing you ask leaves this computer.';
}

export interface Leaves { what: 'documents' | 'questions' | 'gmail' | 'internet'; title: string; text: string }

/** The lock's list: each thing, and where it goes. Gmail is listed only while it is connected. */
export function outwardLines({ lookup, mail, remoteModel }: Outward): Leaves[] {
  const lines: Leaves[] = [
    { what: 'documents', title: 'Your documents', text: remoteModel ? 'Kept here. The passages used to answer are sent to the model’s computer.' : 'Stay here.' },
    { what: 'questions', title: 'Your questions', text: remoteModel ? 'Answered by a model on another computer.' : 'Answered by a model on this computer.' },
  ];
  if (mail) lines.push({ what: 'gmail', title: 'Gmail, connected', text: 'A question asked of Gmail is searched at Google.' });
  lines.push({ what: 'internet', title: lookup ? 'Internet lookup, on' : 'Internet lookup, off', text: lookup ? 'The words of live questions are sent to search engines and weather services.' : 'Nothing is sent to search engines.' });
  return lines;
}
