# Security

## What capexempt holds

It runs on your own computer and stores, in its local database and in `data/`:
your resume and profile, your applications, mail from your application inbox, your AI
provider API key, your Gmail sign-in token or IMAP app password, and (if you enable it) the
password it uses to create job-site accounts. Secrets live in `data/settings.local.yaml`,
which git ignores.

## It has no login

The dashboard and API trust whoever can reach them. `docker-compose.yml` therefore binds
every port to `127.0.0.1`, so only your own machine can connect. **Don't change that to
`0.0.0.0`, put it behind a public URL, or run it on a shared server.** Anyone who could
reach it could read your mail and resume and send email as you.

## Good practice

- Use a password for job-site accounts that you use nowhere else.
- For Gmail, prefer Google sign-in (read-only unless you allow replies) to an app password,
  and revoke it from Settings or myaccount.google.com/permissions when you stop using it.
- Keep `data/` out of backups you share and out of git.

## Reporting a vulnerability

Please don't open a public issue for a security problem. Use GitHub's private
vulnerability reporting ("Report a vulnerability" under the repository's Security tab),
with steps to reproduce. You'll get a reply within a week.
