# Install Teams for Codex

Preview the optional dependencies with `legion setup --teams`. After the owner approves, answer `y` at the prompt or run `legion setup --teams --yes`. Windows Credential Locker and Linux Secret Service have unit-test coverage and are awaiting live verification. Live vault verification covers macOS Keychain.

## Create the bot and set up its identity

1. Sign in to Teams Developer Portal with your own Microsoft Entra work or school account in the tenant where you will use the bot. Go to **Tools → Bot management → Teams-managed bots** and create a new bot. Use the bot's own Entra app registration in that tenant. Open that registration in the Microsoft Entra admin center and find its **Application (client) ID** and **Directory (tenant) ID** on **Overview**. Review any consent requested for your app. If your organization requires admin consent for the registration or its permissions, ask your IT admin to grant it. [Teams Developer Portal](https://dev.teams.microsoft.com/), [Microsoft's registration guide](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/registering-agent-teams-platform)
2. In **Bot management**, open the bot's **Configure** page. Under **Delivery method**, choose **Socket mode** and save. Microsoft offers socket mode in public preview for new bots. Legion uses it for this private deployment. [Microsoft's delivery guide](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/configure-delivery-methods-for-agents)

## Package and install the personal app

1. In Developer Portal, create an app under **Apps** and fill in **Basic information** and **Branding**. Under **App features → Bot**, select the bot you created and choose **Personal** as its only scope. The Teams app has its own app ID. In the manifest, `bots[].botId` is the bot's application client ID and `bots[].scopes` is `["personal"]`. [Developer Portal app configuration](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/manage-your-apps-in-developer-portal)
2. Download the app package from **Publish → App package**. The root of the ZIP contains `manifest.json` and the two PNG icons, one color and one outline. If you make the ZIP yourself, zip the files directly. Use **Publish → App validation** to validate the package and fix any errors before uploading. [App package requirements](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/apps-package)
3. In Teams, select **Apps → Manage your apps → Upload an app → Upload a custom app**. Select the ZIP, choose **Add**, then **Open** to reach the personal chat. If you see “Permissions needed. Ask your IT admin” or the upload option is missing, ask your tenant's Teams admin to allow custom app upload and installation for your account. Use Teams on the web if the desktop app install fails. [Custom app upload](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/deploy-and-publish/apps-upload)

With the personal chat open, use the [connection guide](connect.md) to pair.
