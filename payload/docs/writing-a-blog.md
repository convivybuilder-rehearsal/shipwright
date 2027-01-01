# Writing a blog

Every install can write and publish a blog from Orient, your crew's team site, and can publish
that same blog to an external site you configure yourself. Like a bead, which is a project's short
description of where it is going, this page describes Builder as it is designed to work, and the
system is still catching up to that design.

## Writing and publishing on the team site

The Writing Desk is where you write. Open it at `/writing-desk` on Orient, in the top navigation
beside the Reading Room, Orient's page of the documents chosen for each member (a different thing
from the Reference Room). Everyone who can sign in to Orient sees the Writing Desk, and what it shows
you depends on your role. Everyone but a contractor also has a **Blog posts** page, under Documents
at `/reference/blog-posts`, listing every post in full.

Press **+ New post** and give the post a title and a slug, the short form of the title that becomes
part of its address. The editor has two buttons, **Save** and **Publish**, and each writes a new
revision of the post to the Archives, Builder's record of what happened. There is no preview button:
Blog posts already renders a draft as formatted Markdown for anyone who can write posts, so that page
is the preview.

The post's author is whoever is signed in. A browser session is attested as a human being, so while a
writer can declare their own post collaborative or written by a model, nobody can mark a post as
written by a human by hand.

A draft is readable only by a role that can write posts: admin, member or product owner, and a
contractor never sees that a draft exists. A published post is open wider: every signed-in person on
the team site, contractors included, can read its full text on its own page inside Orient, reached
from the Writing Desk's **Published list**. An agent is refused either way, draft or published.

Publish refuses an empty post. A published post can be edited and published again, and each
publication keeps the post's first publication date; there is no way to unpublish it.

None of this needs setting up. The Writing Desk and Blog posts ship with Orient, and a post's
revisions already live in the Archives. Until you configure an external site, as the next section
covers, pressing Publish still succeeds and tells you only that the post was not pushed anywhere
else.

## Publishing to an external site

An install has at most one external publishing target. You store it in Orient, on the Writing Desk's
**Publishing** panel, and only a person whose role is admin may change it; the panel refuses an
agent too. It holds no secret of its own and never asks you for a token, a key or a login.

The first kind of target is a GitHub repository. The panel's fields are:

- **Repository**, as `owner/name`, required.
- **Branch**, `main` by default.
- **Format**, either `markdown-posts` (the default) or `corpus-json`.
- **Path**, `_posts` by default for `markdown-posts`, `corpus.json` by default for `corpus-json`.
- **Post address**, optional: an `https://` address containing `{slug}` and, if you want, `{year}`,
  `{month}` and `{day}`, all after the site's host, for example
  `https://blog.example.org/{year}/{month}/{slug}/`. Orient refuses an address with a placeholder
  in the host, such as `https://{slug}.example.org/`.
- **Build trigger**, optional: a repository, workflow file and ref to run, for a site whose build
  lives somewhere other than the repository you publish to.
- **Enabled**.

Post address decides where the Writing Desk's Published list sends a reader, and what the editor
tells you when you publish. Set it, and the list links each post to its address on the external
site, naming that site by its host. Leave it unset, as every install does until its operator
configures a target, and the list links each post only to its own page inside Orient, naming no
external site.

`markdown-posts` writes each published post to `<path>/<YYYY-MM-DD>-<slug>.md`, dated by the post's
first publication, with front matter giving its title, date, update date, author and authorship,
followed by the body. That is the layout Jekyll reads, so a repository served by GitHub Pages builds
the blog with no workflow of its own. Orient writes only its own post files and leaves everything
else in the repository, a theme included, exactly as it was.

`corpus-json` writes the whole published corpus to one JSON file instead, for a site that renders its
blog from a single file rather than one file per post.

Orient pushes on every publish, and editing a published post and publishing it again is a publish, so
an edit reaches the site too. Each push is one commit on top of the branch's current head; a push
that would change nothing makes no commit, and no email address reaches the repository. Publish
succeeds whatever the push does. The panel shows the time and commit of the last push, or the reason
there was none, and two buttons: **Push now**, which pushes the whole published set again and catches
up a push that had failed, and **Check**, which tests the credential and reads the branch without
writing to it.

The credential behind this is a GitHub App, which you create for the blog alone and install on that
one repository, with Contents read and write and Metadata read only. Its private key is held by root
by the Individuator, the root-run service that mints Builder's short-lived credentials, and Orient
itself holds no GitHub credential: for each push, it asks the Individuator for a token good for that
one repository and a short time. Type a repository into the
panel that the App is not installed on, and the push reaches nothing there. Your own GitHub login,
your tokens and your admin rights never reach Orient or any agent.

A site that builds from the repository it is published to needs no build trigger at all, because
Orient's own pushes start that repository's push workflows.

## Setting up a GitHub-hosted blog

Create the App for the blog with:

```bash
python3 ~/src/shipwright/bin/create-github-app --journal --repository <owner>/<name>
```

It makes a GitHub App that can write only that one repository, through a page you confirm in your
own browser, the way [Connecting GitHub](connecting-github.md) has you confirm the agents' own App.
Once you confirm it, the command prints the address to install the App at, a line that finds which
release of the Individuator's installer this machine runs, and two commands, run as root, that hand
the App to the Individuator.

1. At the address the command printed, install the App on `<owner>/<name>`, the one repository it names.
2. Run the line that finds the installer's release, and put the release it prints where the second
   root command says `<commit>`.
3. Run the first root command. It prints the path of the file it wrote; put that path where the
   second root command says `<config file>`, then run the second.
4. If `<owner>/<name>`'s branch rules block a direct update to its branch, add the App to the ruleset's
   bypass list, in Always allow mode.
5. Delete the copy of the App's private key that the command names on your own account; the
   Individuator holds the key it needs from here on.

Then enter the repository, branch, format and path on the Writing Desk's Publishing panel, and press
**Check**.
