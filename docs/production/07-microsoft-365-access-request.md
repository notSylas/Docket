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

## 6. Exact permission list

All of these are **Microsoft Graph > Delegated permissions**. Add none under "Application permissions".

| # | Permission | Stage | Needed? | Admin consent by default |
|---|---|---|---|---|
| 1 | `User.Read` | 1 | Required | No |
| 2 | `offline_access` | 1 | Required | No |
| 3 | `Mail.Read` | 1 | Required | No |
| 4 | `Mail.Send` | 2 | Required to send replies | No |
| 5 | `Mail.ReadWrite` | 2 | Optional ("Edit in Outlook") | No |
| 6 | `Chat.Read` | 3 | Required for Teams chats | No |
| 7 | `Team.ReadBasic.All` | 3 | Required for channels | No |
| 8 | `Channel.ReadBasic.All` | 3 | Required for channels | No |
| 9 | `ChannelMessage.Read.All` | 3 | Required for channels | **Yes** |
| 10 | `ChatMessage.Send` | 4 | Required to reply in chats | No |

The safest start is **stage 1 only** (permissions 1 to 3). Later stages can be added to the same registration.

## 7. Step by step

**Microsoft Entra ID** is Microsoft's sign-in and access system for organisations (formerly Azure Active Directory). Registering an application there gives it an identity, and lets the organisation decide what it may access.

### Step 1: agree the scope (requester and IT)

Decide which stages are allowed, who will use the application (to start, only me), and who will do the steps below.

### Step 2: register the application (IT)

Needs at least the **Application Developer** role.

1. Sign in to <https://entra.microsoft.com>.
2. Go to **Entra ID > App registrations > New registration**.
3. **Name:** `Docket`.
4. **Supported account types:** **Single tenant only**.
5. Select **Register**.

### Step 3: set up desktop sign-in (IT)

1. In the new registration, open **Manage > Authentication**.
2. Select **Add a platform > Mobile and desktop applications**.
3. Enter the redirect URI exactly: `http://localhost`, and save.
4. Under **Advanced settings**, set **Allow public client flows** to **Yes**, and select **Save**.
5. Create **no** client secret and upload no certificate.

Microsoft's portal wording changes from time to time, so a label may differ slightly.

### Step 4: add the permissions (IT)

1. Open **API permissions > Add a permission > Microsoft Graph > Delegated permissions**.
2. Tick the permissions agreed in step 1, using the list in section 6. `User.Read` is normally there already.
3. Select **Add permissions**.

### Step 5: give admin consent (IT)

Can be done by a **Cloud Application Administrator**, **Application Administrator** or **Privileged Role Administrator**.

1. On the same **API permissions** page, select **Grant admin consent for** (organisation name).
2. Confirm, and check that each permission shows as granted.

### Step 6: limit the application to named users (IT)

Without this, other people in the organisation may be able to sign in to it.

1. Go to **Entra ID > Enterprise apps > All applications** and open **Docket**.
2. Under **Manage > Properties**, set **Assignment required** to **Yes**, and select **Save**.
3. Under **Users and groups > Add user/group**, select the user, then **Assign**.

Microsoft notes that Global Administrators can sign in regardless of this setting.

### Step 7: send back two values (IT to requester)

From the registration's **Overview** page:

- **Application (client) ID**
- **Directory (tenant) ID**

Neither is a password. No secret or password should be sent to anyone.

### Step 8: build and test (developer)

1. Build the Microsoft connection for the approved stages.
2. Test against made-up data first.
3. Sign in with the approved account, and check that Microsoft's screen lists only the agreed permissions.
4. Read a few of my own messages. For sending, send the first test message to myself.
5. Report back to IT what was tested.

### Removing access later (IT)

| To | Do this |
|---|---|
| Stop one user | **Enterprise apps > Docket > Users and groups**, select the user, **Remove** |
| Block all sign-ins | **Enterprise apps > Docket > Properties**, set **Enabled for users to sign-in?** to **No** |
| Withdraw one permission | **App registrations > Docket > API permissions**, the three dots beside it, **Revoke admin consent** |
| Remove the application | **App registrations > Docket > Delete** |

Blocking or revoking stops new access. An access token already issued can keep working for a short time until it expires.

Microsoft's instructions: [register an app](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app), [desktop app setup](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration), [admin consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent), [assigning users](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/assign-user-or-group-access-portal).

## 8. Data and security

These are commitments for the design. They must be checked once it is built.

- Messages are read when needed and processed on the user's computer.
- The search words from a question go to Microsoft, to find the messages.
- The sign-in is kept in the operating system's protected keyring, not in a plain file.
- Disconnecting removes the stored sign-in. IT can also revoke access in Entra at any time.
- Every send is started by the user's click.

## 9. Where the product stands today

- Docket is early and experimental, and currently runs on Linux only.
- No Microsoft connection exists yet. A Gmail connection that only reads has been built, and has been tested only against a stand-in, not a real mailbox.
- Drafting, sending and status summaries are not built.

## 10. Decisions needed from IT

| Question | Answer |
|---|---|
| Which stages may go ahead (1 to 4)? | |
| May `Mail.ReadWrite` be granted, or should we do without it? | |
| Who gives admin consent, and how do I request it? | |
| Do access rules block a Linux computer? | |
| Any rules on keeping message text on a laptop, or on telling colleagues? | |
| Tenant ID and Application ID, once registered | |
