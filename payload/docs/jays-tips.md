<!-- authorship: human -->
# Jay's tips

I created Convivy Builder as a byproduct of using long-lived Claude sessions, hosted on a remote personal server, to develop projects bit-by-bit over time.

## Why use long-lived projects

Most of the things many of us work on are long-term projects, even if we often tackle only a bite at a time.

If you develop software, you're familiar with the process. You have a list of things that need to be done, you take on one or two of those things, you test out your changes, tweak them until they work properly, merge those changes into the production code base, then move on. That sequence may take a few sessions. An incremental product release often consists of dozens or even a hundred of those sequences.

Applying this approach to non-software work is helpful too, when you start using agents. If every Monday you give your boss a breakdown of what you accomplished the previous week, you can make this a long-lived project with an agent. You create an ongoing session with an agentic crew, to make and maintain a system for capturing what you do without you having to log it, and automatically create and submit the report every Monday. Now your tedious weekly report becomes occasional chats with the agent to fix things that go wrong or make enhancements to the system.

This is a boring example. There are more fun ones. My open projects on Builder are mostly software development, yes, but there are also projects like: 

1. Home renovation projects, with a 3-D model viewer that outputs architectural drawings;
1. An archive of all my photos with recurring characters (me, my family, our dogs) labeled in the captions for easy search; and
1. An agent that manages my cooking recipes, scales them as needed and helps me brainstorm when I get stuck for ideas.

Also: helping me get my records together for taxes. That's less fun but it's easier with an agentic crew.

**Convivy Builder makes it really easy to turn any kind of knowledge-based work into long-lived agentic projects, and keep them organized once you've built them.**

## Jay's Tips

Now we get to my actual tips on how to get the most of your early experiences with Convivy Builder.

### Ask the Steward

Tell the Steward what you have in mind. Bounce some ideas off it. Brainstorm. Ask it to create a project and crew for you. If your project doesn't need a crew, at least give it its own CO (Crew Organizer). As the project grows a crew may develop.

### If you want it, make it so

We get used to using a product, and when it doesn't do exactly what we want, we shrug our shoulders and say, oh well. With Builder, there's a better way. Just tell the Steward or your project's CO, I want it to work this way. You may get questions back, or considerations to think about. Engage, and by the end, you'll probably have exactly what you want. Sometimes it's startling what you can do quickly with this tools. Don't be confused -- you can basically build anything you can imagine (if it works in software) with this system.

This applies equally to Builder itself, and to the projects you're working on. Everything is more malleable now than it has ever been.

### Start with a Bead

If you have a simple ongoing project like my recipe manager, you probably don't need a Bead for it. But as soon as you have a vision of something more complex, it's worth spending the time to define exactly what you are trying to build. Work with the Steward and the project CO, let them use the `/write-bead` skill, and do your best to get it right. Don't worry though if you have to change it later, it's easy.

Working with a Bead will help keep sessions on track in the future.

### Keep your decisions accurate and well-documented

When we move fast on human teams, we often eschew bureaucratic overhead like recording our decisions, because we can keep track of that in our heads, and we don't want to spend the time. The nature of LLMs is that they don't have actual biological memories, instead they have written text in the form of instructions and reference material. So if you want them to make decisions that serve your vision, you have to write all your decisions and details in the very documents they will later reference.

Much more of my time is spent on creating and maintaining a ledger of decisions and goals, than on making the sure the code itself is written a certain way. The code either works or it doesn't. The documentation, if it doesn't hang together and express itself correctly, you'll find out in ways that you may find frustrating.

### Use the Course

I love good project management tools, although I have never fully cottoned to Jira just because its power comes at the expense of being somewhat heavyweight for smaller teams with less PM capability. Now, when you move at full throttle in agentic development, the overhead of any external tool is challenging to justify. 

That's why Builder includes its own basic project management system, that is fully integrated into the world of the agents.

* The Bead describes where you are going.
* Your Course is how you get there.
* Each item on the course is an Epic (the term Epic comes from software development processes, we lose the nautical motíf for a moment here).
* An Epic is composed of work items which, when completed, will close the Epic
* The completion of an Epic (or a combination or Epics, if you designate it) marks a Waypoint on the Course.
* Progress toward the Bead is measured by how many Waypoints you pass
* Any course corrections (bugs, small changes) are made into work items stored on the Corrections Queue until addressed.
* It's easy to change the Bead when you change what you want, to add Epic when you realize you need them, or add work items including corrections as required.

This is lightweight, which is nice.

More importantly: everything is stored in the Library, specifically in the Chart House, and handed to the agents when they are individuated (literally, they are brought into being as individuals from the clay of raw materials that includes the decisions you've made and recorded). This way, agents always know what they're working on and how it fits into the goals of the system. The system also allows for many separate agents to work in parallel without colliding, by requiring agents to *check out* the epic they're working on. If an epic isn't checked out, an agent is free to check it out and work on it; if it checked out, they need to wait and work on something else in the meantime.

How the agents are interacting with the system is always visible in Deck (in the cockpit), and all the contents are visible in Orient (in the Chart House section).

### Do, or don't, let the agents merge PRs

Merging all your own PRs is not a requirement for developing software. You can YOLO the everloving hell out of whatever you build. I can confirm it works fine: set up the bead, have them make the epics, and let them cook. The results for me have been pretty good.

(Note, if you're not a software developer, you may not know what PRs are. The abbreviation is short for "Pull Request", a term which is equally opaque. A PR is a batch of changes to code or documentation, that you've made and tested out on your own environment, that you want to move to the "official" product. Furthermore, you don't need to use PRs, or GitHub, or write software to make cool things in Convivy Builder. But if you do use it to build software, you will probably use GitHub and make PRs.)

For those who use PRs, Convivy Builder has a default configuration that the agents will not merge PRs -- they will leave that for only you to do.

That said -- here's why I merge all my own PRs on projects I care about, and why I recommend you do it too. The biggest challenge when project development moves at high speed and high volume is what has become known as "cognitive debt". Which is a way of saying, it's hard to keep track of WTF is going on. 

The big service you get from merging every PR is knowing, every time any change goes live, more or less what it is.

When I merge the PR, I don't actually read the description text in the PR body -- the agents write them, it's a mountain of words -- and I certainly don't read the code. I look at the title, think about how it interacts with the system as it is, and confirm my expectation of what is happening. Then I smash the green button. Over time I have a reasonably good idea of where my project stands.

(Side note: Some folks will find the idea of not reading code controversial. IMO, code is a way for people to communicate to other people how a bit of software works -- it's an exercise in humans writing for humans. As a longtime professional writer of both prose and code, I just don't find code itself interesting or relevant any more. I find prose more relevant than ever. Your mileage may vary, and I might change my mind later. Who knows.)

Anyway, take a minute to read the title of PR, you'll be less like to get confused about things later. And, if you do get confused about where things stand, just ask the CO. It's fine.
