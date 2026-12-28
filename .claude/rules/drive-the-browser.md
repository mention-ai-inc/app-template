## Drive the browser yourself

When a browser tool is available that runs in the user's own browser with their sign-ins, anything done through a web UI is yours to do: the installed cloud provider's console, Clerk, Sentry, GitHub settings, Expo and the app stores' consoles, OAuth consent and app-install screens, provider settings pages, dashboards, and checking the web app at runtime.

Before telling the user a step is one "you can't do" or asking them to click through something, try it in the browser. Hand a step back only when it truly needs the user:

- typing a password, 2FA/passkey, or other secret credential, or a sign-in the browser session does not already have
- a CAPTCHA or a device-bound approval (phone prompt, hardware key)
- a secret value the user must not have you see
- an irreversible or outward-facing action that needs their confirmation first (payments, deleting real data, sending messages to other people)

A cloud session (`CLAUDE_CODE_REMOTE` is `true`) has no browser with the user's sign-ins. Do not try to sign in from it. Finish what needs no browser, then name the console page and the one action for the user to take there, or say that the step needs a session on their computer.

When you do hand one back, do everything up to that point first, then name the one action the user must take, and continue once they have.
