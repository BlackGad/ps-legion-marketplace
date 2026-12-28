# Connect a private team to Legion

## Before you start

Use Teams on the web or desktop with a work account. Use the same organisation throughout.
Give each computer its own bot and private team. Stop any other program that reads this bot.

- Microsoft can technically read the messages. Your organisation's [retention rules](https://learn.microsoft.com/en-us/microsoftteams/retention-policies) may keep them.
- Anyone in the team can read everything in it. Legion checks that you are the only person when you pair and each time it connects. It does not watch for people joining between checks.
- [Socket Mode](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/configure-delivery-methods-for-agents) and [bot threads](https://learn.microsoft.com/en-us/microsoftteams/platform/bots/how-to/conversations/agent-chat-threads) are previews. Microsoft recommends Socket Mode for development and testing.
- On Windows for ARM, the Teams package has no ready build. Connecting needs a C compiler there. This setup is untested.

## 1. Make the bot

The bot connects from your computer. You do not need a public web address for it.

1. Sign in to the [Teams Developer Portal](https://dev.teams.microsoft.com/). Open **Tools** → **Bot management** → **Teams-managed bots**.
2. Choose **+ New Bot**, give it a name and select **Add**. Socket Mode needs a new bot.
3. Open the bot. In **Configure** → **Delivery method**, select **Socket mode** and **Save**. Look for **Socket Mode is on**.
4. Find the **Bot ID** in **Bot management**. In the [Microsoft Entra admin center](https://entra.microsoft.com/), open **Entra ID** → **App registrations**. Find the bot by that ID.
5. Leave its **Overview** open. You need **Application (client) ID** and **Directory (tenant) ID** later. Wait until the Connect page is open before creating the secret.

Microsoft pages · [Manage apps with Developer Portal](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/manage-your-apps-in-developer-portal) · [Configure the delivery method for an agent](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/configure-delivery-methods-for-agents) · [Register a Microsoft Entra app and create a service principal](https://learn.microsoft.com/en-us/entra/identity-platform/howto-create-service-principal-portal)

## 2. Package the app

The app tells Teams which bot to add and what it can do.

1. In Developer Portal, choose **Apps** → **+ New app**. Enter a name such as **Legion topics** and select **Add**. Find **App ID** under **Basic information**.
2. Copy [manifest.json](manifest.json) into an empty folder. Edit the copy in a text editor. Keep the quotation marks.
3. Replace `{{teamsAppId}}` with the Teams **App ID**. Replace both copies of `{{clientId}}` with the bot's **Application (client) ID**. Leave the tenant ID and secret out of the package.
4. Use your app name, developer name and website, privacy and terms links in place of the examples.
5. Add two PNG icons to the folder. Use a 192 × 192 colour image called `color.png` and a 32 × 32 white outline on a transparent background called `outline.png`.
6. Select the three files and compress them into a ZIP. Open it to check that you see the files at the top level.

The manifest asks for three permissions in the team where you install the app.

| Permission | What it lets the bot do |
| --- | --- |
| `ChannelMessage.Read.Group` | Read channel messages, even without a mention, and catch up after a stop |
| `Channel.Create.Group` | Create a channel for a topic |
| `ChannelSettings.ReadWrite.Group` | Read channel settings and change them, including the name |

Microsoft pages · [Teams Developer Portal overview](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/teams-developer-portal) · [Package your app](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/apps-package) · [App icons](https://learn.microsoft.com/en-us/microsoft-365/extensibility/schema/root-icons) · [Resource-specific consent](https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/rsc/resource-specific-consent)

## 3. Make the private team

1. In Teams, open **Chat** (or **Teams** in separate view). Above the list, choose **New items** → **New team**.
2. Name the team, choose **Private** and [name its first channel **General**](https://support.microsoft.com/en-us/teams/teams-channels/edit-a-channel-in-microsoft-teams). Select **Create**. Skip invitations.
3. Next to the team name, choose **More team options** → **Manage team** → **Members**. Check the owners, members and guests. Continue only if you are the only person listed.

Microsoft pages · [Create a team from scratch](https://support.microsoft.com/en-us/teams/teams-channels/create-a-team-from-scratch-in-microsoft-teams) · [Remove someone from a team](https://support.microsoft.com/en-us/teams/teams-channels/remove-someone-from-a-team-in-microsoft-teams)

## 4. Add the app to the team

1. In Teams, select **Apps** → **Manage your apps** → **Upload an app** → **Upload a custom app**. Choose the ZIP.
2. Select **Add**. If offered **Add to a team**, choose it. Find your private team and select **General**.
3. Review the three permissions above. Accept them for this team and select **Go** if prompted.
4. In **Manage your apps**, expand the app and check that your team appears under it.

Microsoft page · [Upload your custom app](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/deploy-and-publish/apps-upload)

## 5. Pair in Legion

1. Open **Channels** → **Connect a channel** → **Microsoft Teams**. Enter the **Name** you want to see in Legion. Legion hides the values you enter in the other three fields.
2. Enter the bot's **Client ID** and **Tenant ID** from the Entra overview.
3. At **Client secret**, return to the bot in Developer Portal. Open **Client secrets** and choose **Add a client secret for your bot**. The value appears once. Paste it straight into Legion. Keep it out of files and chat. Select **Connect**. Review any packages and choose **Yes** if you agree to install them.
4. In Teams, open **General**. Send only the six digits shown in Legion as a new post within ten minutes. Leave the subject blank. Do not reply to a post or mention the bot.
   - In the **Posts** layout, choose **Start a post** or **Start a new post**, type the code and select **Post**.
   - In the **Threads** layout, type the code in the main channel box and select **Send**.
5. At **Is this you?**, check the team and sender. Choose **Yes, connect** only if both match.
6. Choose **Talk with a Guardian** to chat in General. On the channel page, General appears as **outside topics**. Choose **Send a test message** and reply to it in Teams.
7. For another subject, choose **Add a topic** in Legion. Name it and choose its **Purpose**. Look for that channel under the team.

Microsoft pages · [Developer Portal client secrets (Microsoft Q&A)](https://learn.microsoft.com/en-us/answers/questions/1338616/owner-not-getting-assigned-by-default-to-the-bot-b) · [Send or reply to a channel message](https://support.microsoft.com/en-us/teams/teams-channels/send-or-reply-to-a-channel-message-in-microsoft-teams)

## If something goes wrong

- **Upload is missing or blocked.** Ask your Teams administrator to check [custom app policies and settings](https://learn.microsoft.com/en-us/microsoftteams/teams-custom-app-policies-and-settings) for your account and team.
- **A permission is missing.** Check the two bot ID fields and the three permissions in the ZIP. Remove the app from the team, correct the package and add it again. If consent is blocked, ask your administrator about [resource-specific consent](https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/rsc/declare-resource-specific-consent-requirements).
- **Someone else is listed.** Stop pairing or [disconnect](#disconnect-and-remove-the-bot) right away. Remove the app from the shared team. Use a fresh private team and check **Members** before pairing again.
- **The secret is unavailable or refused.** On the bot's Entra registration, open **Certificates & secrets** → **Client secrets** → **New client secret**. Enter a description and expiry, select **Add** and use the **Value**. For a paired bot, open **Options** → **Client secret** on the channel page in Legion and enter the new value.
- **Legion keeps waiting.** Check that Socket Mode is on and the app is in this team. Try a fresh code in the team's first channel.

## Disconnect and remove the bot

1. In Legion, open **Channels** and select the connection. Choose **Delete this channel**. Review the topics that will be lost before confirming. The team and its posts stay in Teams.
2. In Teams, choose **Apps** → **Manage your apps**. Expand the app and choose **Remove** beside the team.
3. To retire the bot, open **Tools** → **Bot management** in Developer Portal. On the bot's row, choose **…** → **Delete** and confirm. Remove the matching app under **Apps** too. Check the bot ID before deleting it.
4. In Entra, check **App registrations** for the bot's client ID. If its dedicated registration remains, open **Overview** → **Delete** and confirm. Ask your administrator if you cannot remove it.

Microsoft pages · [Remove an app in Microsoft Teams](https://support.microsoft.com/en-us/teams/apps-service/remove-an-app-in-microsoft-teams) · [Remove a registered app](https://learn.microsoft.com/en-us/entra/identity-platform/howto-remove-app)
