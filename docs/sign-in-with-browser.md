# Sign in with a web browser

Use this if the email and password don't work, or if you'd rather not type your Volvo password into Home Assistant. You sign in on Volvo's own page, then copy the address it ends on. You need **Chrome or Edge** on a computer, as Safari doesn't show that address.

1. In Home Assistant, choose **Sign in with a web browser** and copy the address of the sign-in link (right-click it). Leave the dialog open.
2. In Chrome or Edge, open a new tab, then open **DevTools** (F12, or ⌥⌘I on a Mac).
3. On the **Network** tab, tick **Preserve log**.
4. Paste the address into that tab. If Volvo asks where to sign in, choose **All other countries**. Then sign in, including the one-time code.
5. The page goes blank or shows an error. That's expected: Volvo is trying to open its phone app. In the Network tab, find the last entry, `callback?code=…`, usually in red.
6. Right-click it and choose **Copy → Copy URL**. It starts with `volvooncall://auth/callback?code=`.
7. Paste it into Home Assistant.

If you close the dialog and start again, use the new link. An address from an earlier attempt won't work.

<img src="images/devtools-callback.png" alt="Chrome DevTools on the Network tab with Preserve log ticked, showing the failed volvooncall:// callback entry and its Request URL" width="75%">
