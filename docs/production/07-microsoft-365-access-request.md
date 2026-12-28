# Microsoft 365 access request: Outlook and Teams, read only

**For:** the IT / Entra ID administrator
**Request:** register one application and grant read-only, signed-in-user access so that Docket can answer a user's questions from their own Outlook mail and Teams messages.
**Status:** the Microsoft connector is **not built yet**. This request is to find out what can be approved before building it.

## 1. What it is for

Docket is a document assistant that runs on the user's own computer. The answering model runs locally. The aim is to let a manager ask questions such as:

- What did the client commit to on the renewal?
- Why is the release delayed, and who is handling it?
- What is waiting for my decision?

Answers are to show the source message, sender and date.

## 2. How it would work

```mermaid
flowchart TD
    A["User signs in with a work account<br/>in the system browser"] --> B["Microsoft shows the read-only permissions"]
    B --> C["User asks a question"]
    C --> D["The computer fetches matching messages<br/>from Microsoft Graph over HTTPS"]
    D --> E["A local model answers on the computer<br/>and shows the source messages"]
    classDef card stroke:#16A34A,stroke-width:2px,rx:8,ry:8
    class A,B,C,D,E card
```

## 3. Permissions requested

All are **delegated**: the application can see only what the signed-in user can already see. **No application (tenant-wide) permissions** are requested.

| Permission | What it allows | Admin consent by default | Needed for |
|---|---|---|---|
| `User.Read` | Sign in and read own profile | No | Sign-in |
| `offline_access` | Stay signed in until revoked | No | Not signing in at every start |
| `Mail.Read` | Read own mail | No | Outlook |
| `Chat.Read` | Read own Teams chats | No | Teams chats |
| `Team.ReadBasic.All` | List the names of teams the user belongs to | No | Finding channels |
| `Channel.ReadBasic.All` | List channel names | No | Finding channels |
| `ChannelMessage.Read.All` | Read channel messages the user can see | **Yes** | Teams channels |

The "admin consent" column is the permission's own default in Microsoft's [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference). **Your tenant's consent policy can require admin consent for all of them.** Microsoft has announced tighter default policies for Exchange and Teams content ([MC1163922](https://mc.merill.net/message/MC1163922), a third-party copy of the Message Center post). Please check what applies to this tenant.

Meeting transcripts, files in SharePoint or OneDrive, calendars and any send, write or delete access are **not** requested.

The work can also be approved in stages: mail first, then chats, then channels.

## 4. App registration

| Setting | Value |
|---|---|
| Supported accounts | This organisation's directory only (single tenant) |
| Platform | Mobile and desktop applications |
| Redirect URI | `http://localhost` |
| Allow public client flows | Yes |
| Client secret or certificate | None. The sign-in uses the authorisation code flow with PKCE |

Please send back the **Directory (tenant) ID** and **Application (client) ID**. Neither is a password.

## 5. Data handling

These are design commitments for a connector that does not exist yet. They need to be verified once it is built.

- Read only. Nothing is sent, changed or deleted in Outlook or Teams.
- Questions are answered by a model on the user's computer. Message text is not sent to an AI service.
- The sign-in token is to be kept in the operating system's keyring, not in a plain file.
- Disconnecting removes the stored sign-in. Access can also be revoked in Entra at any time.
- Search words from a question are sent to Microsoft in order to find messages.

Please also tell us about any policy on: keeping message text on a laptop, data loss prevention, conditional access (for example, unmanaged or Linux devices), and notice to staff whose messages appear in a manager's search.

## 6. Current limits of the product

- Docket is an early, experimental product and currently runs on Linux only.
- No Microsoft connector exists. A Gmail connector has been built but has only been tested against a stand-in, not a real mailbox.
- Summaries such as "this week's risks and decisions" are not built.

## 7. Decisions needed

| Question | Answer |
|---|---|
| Is an app with these delegated permissions allowed? | |
| Which stages: mail, chats, channels? | |
| Who grants admin consent, and how is it requested? | |
| Do conditional access rules block a Linux desktop? | |
| Any conditions on storage, retention or notice to staff? | |
| Tenant ID and client ID (once registered) | |
