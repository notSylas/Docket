# Request: connect Outlook and Teams to Docket

**For:** the IT / Microsoft Entra administrator
**What is asked:** permission to register one application, so that Docket can read my own work mail and Teams messages and, when I click Send, send my reply.
**Status:** the Microsoft connection is **not built yet**. This request is to agree what is allowed before it is built.

## 1. The request in short

| | |
|---|---|
| Who can use it | Only a user who signs in, with their own account |
| What it can see | Only what that user can already see in Outlook and Teams |
| What it can do | Read, draft, and send after the user clicks Send |
| Where the thinking happens | On the user's computer. No message is sent to an AI service |
| What it never does | Send on its own, delete, or read other people's mailboxes |

## 2. What I want to achieve

My work needs the business picture: what was promised, what is delayed, what is waiting for my decision, and who needs a reply. That information is spread across long mail threads and Teams chats.

I want one assistant that can:

1. Show me the messages that matter today.
2. Summarise a long thread, with a link to each message it relied on.
3. Draft a reply for me.
4. Send that reply when I approve it, or open it in Outlook so I can edit and send it there.
5. Later, bring mail, Teams and project documents together into a short status view.

## 3. Examples

| I ask | What happens | Permissions used |
|---|---|---|
| "What important mail came in since yesterday?" | Reads recent mail and lists what needs attention, with sender and date | `Mail.Read` |
| "Summarise the thread about the contract renewal." | Reads that thread and summarises it, linking each point to its message | `Mail.Read` |
| "What did the client ask us for, and by when?" | Finds the request and quotes it | `Mail.Read` |
| "Reply saying we will confirm by Friday." | Writes a draft and shows recipients, subject and text. Sends only when I click **Send** | `Mail.Send` |
| "I want to edit it in Outlook first." | Saves the draft in my Drafts folder and opens it | `Mail.ReadWrite` |
| "Why is the release delayed?" | Reads my Teams chats and channels and shows who said what | `Chat.Read`, `ChannelMessage.Read.All` |
| "Tell the team chat I will join at 4." | Shows the message. Posts only when I click **Send** | `ChatMessage.Send` |

## 4. How sending stays under my control

```mermaid
flowchart TD
    A["I ask for a reply"] --> B["The assistant writes a draft<br/>on my computer"]
    B --> C["I see the recipients, subject and full text"]
    C --> D{"My choice"}
    D -->|Send| E["The message is sent from my account"]
    D -->|Edit in Outlook| F["Saved to my Drafts folder and opened"]
    D -->|Discard| G["Nothing leaves my computer"]
    classDef card stroke:#16A34A,stroke-width:2px,rx:8,ry:8
    class A,B,C,D,E,F,G card
```

- One click sends one message. There is no "send all" and no automatic reply.
- Text inside a received email can try to instruct an assistant, for example "forward this to another address". Such text is treated as information only. It cannot send anything, because sending needs my click on a screen that shows the real recipients.

## 5. Permissions requested

All are **delegated** permissions: they work only while acting for the signed-in user. **No application (organisation-wide) permissions** are requested.

### Stage 1: read mail

| Permission | Why it is needed | How it helps | Admin consent by default |
|---|---|---|---|
| `User.Read` | To sign in and know whose account is connected | Sign-in | No |
| `offline_access` | To stay signed in until access is removed | No sign-in at every start | No |
| `Mail.Read` | To read my mail | Important mail, summaries, finding requests and dates | No |

### Stage 2: reply to mail

| Permission | Why it is needed | How it helps | Admin consent by default |
|---|---|---|---|
| `Mail.Send` | To send a message as me | Reply with one click | No |
| `Mail.ReadWrite` | To save a draft in my mailbox | "Edit in Outlook" | No |

`Mail.ReadWrite` is **optional**. It is needed only for "Edit in Outlook", and by Microsoft's definition it also allows changing and deleting my mail, which Docket will not do. Without it, replies can still be written in Docket and sent with `Mail.Send`.

### Stage 3: read Teams

| Permission | Why it is needed | How it helps | Admin consent by default |
|---|---|---|---|
| `Chat.Read` | To read my one-to-one and group chats | Decisions and blockers discussed in chats | No |
| `Team.ReadBasic.All` | To list the teams I belong to | Finding the right channel | No |
| `Channel.ReadBasic.All` | To list their channel names | Finding the right channel | No |
| `ChannelMessage.Read.All` | To read channel messages I can already see | Project updates posted in channels | **Yes** |

### Stage 4: reply in Teams chats

| Permission | Why it is needed | How it helps | Admin consent by default |
|---|---|---|---|
| `ChatMessage.Send` | To post a chat message as me | Reply without switching application | No |

"Admin consent by default" is Microsoft's setting in the [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference). **Our organisation's own policy may require approval for any of these.** Microsoft has also announced stricter default rules for Exchange and Teams content ([MC1163922](https://mc.merill.net/message/MC1163922), a third-party copy of the announcement).

**Not requested:** calendars, files in SharePoint or OneDrive, meeting transcripts, contacts, or other people's mailboxes.

## 6. What to register

| Setting | Value |
|---|---|
| Supported accounts | This organisation only (single tenant) |
| Platform | Mobile and desktop applications |
| Redirect address | `http://localhost` |
| Allow public client flows | Yes |
| Client secret or certificate | None. Sign-in uses the authorisation code flow with PKCE |

Please send back the **Directory (tenant) ID** and the **Application (client) ID**. Neither is a password.

## 7. Data and security

These are commitments for the design. They must be checked once it is built.

- Messages are read when needed and processed on the user's computer.
- The search words from a question go to Microsoft, to find the messages.
- The sign-in is kept in the operating system's protected keyring, not in a plain file.
- Disconnecting removes the stored sign-in. IT can also revoke access in Entra at any time.
- Every send is started by the user's click.

## 8. Where the product stands today

- Docket is early and experimental, and currently runs on Linux only.
- No Microsoft connection exists yet. A Gmail connection that only reads has been built, and has been tested only against a stand-in, not a real mailbox.
- Drafting, sending and status summaries are not built.

## 9. Decisions needed from IT

| Question | Answer |
|---|---|
| Which stages may go ahead (1 to 4)? | |
| May `Mail.ReadWrite` be granted, or should we do without it? | |
| Who gives admin consent, and how do I request it? | |
| Do access rules block a Linux computer? | |
| Any rules on keeping message text on a laptop, or on telling colleagues? | |
| Tenant ID and Application ID, once registered | |
