# The SolidCraft panel: watch, review, give feedback

The SolidCraft panel is an extension in the web console. It shows what the AI does in the CAD app
and lets you answer with more than text: rate single steps, draw on pictures of the part, and
accept the work or send it back. The AI receives all of it in the chat and continues from there.

It works the same with every AI of the web console: Claude Code, GitHub Copilot and models from
Ollama. How to set those up is in [ai-assistants.md](ai-assistants.md). The chat pictures in this
guide show Claude Code as an example.

- [Open the panel](#open-the-panel)
- [Follow the steps](#follow-the-steps)
- [Review the work](#review-the-work)
- [Check what moves](#check-what-moves)
- [Give feedback on your own](#give-feedback-on-your-own)
- [How the chat picks up your review](#how-the-chat-picks-up-your-review)
- [Several projects at once](#several-projects-at-once)
- [Where reviews are kept](#where-reviews-are-kept)
- [Settings](#settings)
- [Problems](#problems)

The panel is part of the image; there is nothing to install. Its texts are English or German,
following the display language of the web console.

## Open the panel

Click the speech bubble with the cube in the activity bar on the left.

![Web console with the SolidCraft panel on the left and the SolidCraft desktop on the right](images/panel-overview.png)

The SolidCraft desktop opens as a tab when the console starts. If you closed it, *Open SolidCraft*
brings it back. Its window shows the design chosen in the panel, as last saved. Claude Code has its own symbol in the activity bar, the spark; the chat for Copilot
and Ollama opens with Ctrl+Alt+I. To see the chat and
the model side by side, drag one of the tabs to the edge of the window.

## Follow the steps

Every command the AI runs in SolidCraft, every slicer run and every stress check appears under
**Steps**, newest first. A green dot means it worked, a red one that it failed. Slicer runs and
stress checks also show their key figures.

This includes designs the AI builds with a script in the terminal (`solidcraft-cli run ... --save`).

When the file of a design changes, the SolidCraft window loads it by itself within a few seconds, whoever wrote
it. The view then goes back to the default. If you have unsaved changes to that design in the window,
they are kept, and the panel asks before it loads the file.

Click the name of a step to see what was sent and what came back:

<img src="images/steps.png" alt="List of steps with the slicer run opened" width="420">

The list symbol with the cross at the top right (*Clear Step List*) empties the list of the project shown.

## Review the work

When the AI has finished a piece of work, it asks for your review. A message appears at the bottom
right, the panel's symbol shows the number of open reviews, and its summary and pictures are at
the top of the panel.

![The panel shows the AI's request with a summary and two pictures](images/review-request.png)

### 1. Mark the pictures

Click a picture to open it for drawing.

![A picture of the part with a green circle, a red circle and a numbered label](images/mark-picture.png)

| Tool | Use |
|---|---|
| *Circle* | Drag over the spot |
| *Arrow* | Drag from the outside towards the spot |
| *Label* | Click the spot, type a note, press Enter. Labels are numbered |
| *Freehand* | Draw any line |
| *Undo*, *Clear* | Remove the last mark, or all. Ctrl+Z works too |

There are eight colours: red, orange, yellow, green, blue, purple, black and white. Red is the
default. Pick one that stands out from the part, or use several to tell things apart, for example
red for "change this" and green for "keep this". The AI gets the colour of each mark by name; say in a
label or the comment what you mean by it.

*Done* keeps the marks. You can open the picture again later and change them.

A label is worth the extra click: the AI gets its text word for word, while a circle alone only
says where to look.

### 2. Rate steps, comment, decide

<img src="images/review-form.png" alt="Filled-in review with a marked picture, a comment and a rejected step" width="420">

- **Steps:** 👍 or 👎. A rejected step gets a line for the reason. You need not rate every step.
- **Comment:** anything about the whole result, including what should stay as it is.
- **Accept** or **Rework:** *Rework* is preselected, so choose *Accept* if you are satisfied.

Then press *Send to the AI*. The steps move to *Reviewed earlier*, so the next review starts with
the new ones only.

## Check what moves

For hinges, slides, gears and the like the AI can add **motions** to its request. They are listed above the
pictures. *Play* opens the player in a tab.

![The motion player: the lid of a box touches the wall behind it, and the bar under the time line is red there](images/motion-review.png)

| Control | Use |
|---|---|
| *Play*, *Pause*, space | Run the motion. *Loop* repeats it |
| ◀ ▶, arrow keys, time line | Go frame by frame, or to any place |
| *Speed* | 0.25× to 2× |
| Red bar under the time line | Parts collide here. Click it to go there. The line below names the parts and the volume they share |
| *Mark this frame* | Draw on this frame as on any picture. The AI is told which frame and step it is |
| *Show in SolidCraft* | Open the design in the app, to turn it and look closer |
| *Move in SolidCraft* | The mechanism in the app follows the time line. Drag the time line to move it by hand |

Rate each motion in the panel with 👍 or 👎; a 👎 gets a line for the reason.

*Move in SolidCraft* does not change the design. It needs a motion study in it. A design that a script
builds without joints can only be played, not moved in the app. "Not checked for collisions" under the time line
means that the AI sent no complete check: ask it for one if it matters.

## Give feedback on your own

You do not have to wait until the AI asks.

1. Turn the model in the SolidCraft tab so that the spot is visible.
2. Press *Capture view* in the panel. The picture opens for marking.
3. Mark it, press *Done*, add a comment and press *Send feedback*.

![A captured view of the model with a circle, ready for marking](images/capture-view.png)

The panel then tells you that the feedback is waiting:

<img src="images/feedback-waiting.png" alt="Panel with the note: 1 feedback waiting, tell the AI in the chat" width="420">

**Now write "see my feedback" in the chat.** Feedback you give on your own does not wake the AI; it
is handed over with your message.

## How the chat picks up your review

There are two ways, depending on whether the AI is waiting for you.

| | The AI is waiting | The AI is not waiting |
|---|---|---|
| When | The AI asked for a review less than 15 minutes ago | You gave feedback on your own, answered later, or stopped the AI or closed the chat meanwhile |
| What you do in the chat | Nothing | Write "see my feedback" |
| What the AI does | Continues by itself as soon as you press *Send to the AI* | Fetches the feedback, then answers |

### While the AI is waiting

The request is a tool call, `request_review`, that stays open in the chat until you answer:

<img src="images/chat-waiting.png" alt="Chat in which the AI has asked for a review and is waiting" width="480">

Your review is the result of that call, so the AI carries on in the same turn and still knows
everything said before. In the review above, one channel was marked "1 mm wider", a screw hole circled in green, the step
`solid.fillet` was rejected with "2 mm radius is enough", and the comment said to keep the screw
holes. The chat goes on like this, without a new message from you:

<img src="images/chat-rework.png" alt="Chat: the AI receives the review, names the two changes, makes them, asks again and is told that the work was accepted" width="480">

The AI says what it understood, changes the design, takes a new picture and asks for the next
review. Here that one was accepted, which ends the work.

What the AI receives is the text below and the pictures with your marks drawn in. This is
the answer to that review, shortened:

```json
{
 "project": "cable-comb",
 "verdict": "rework",
 "comment": "The screw holes are fine, keep them.",
 "steps_rejected": [
  { "server": "solidcraft", "title": "solid.fillet", "comment": "2 mm radius is enough" }
 ],
 "steps_approved": 2,
 "pictures": [
  {
   "picture": 1,
   "title": "Cable comb",
   "marks": [
    { "type": "circle", "color": "green", "x": 0.617, "y": 0.682, "width": 0.085, "height": 0.115 },
    { "type": "circle", "color": "red", "x": 0.65, "y": 0.545, "width": 0.08, "height": 0.19 },
    { "type": "label", "color": "red", "x": 0.76, "y": 0.4, "n": 1, "text": "1 mm wider" }
   ]
  }
 ],
 "record": "/config/workspace/cable-comb/reviews/2026-12-23_164550.md",
 "next": "Rework what the user rejected or marked, then call request_review again with new pictures of the changed places."
}
```

- On **Rework**, the AI is told to fix what you rejected or marked and to ask again with new
  pictures. This repeats until you accept.
- On **Accept**, the AI is told that you accepted the work and finishes.

Positions are fractions of the picture's width and height, counted from the top left. The AI works
out from the picture which face or edge is meant, and may ask if that is not clear.

### After 15 minutes, or for feedback of your own

If you do not answer within 15 minutes, the AI stops waiting and tells you that the review is still
open. It stays in the panel, and you can answer it whenever you like.

What you send from then on waits until the AI fetches it. "See my feedback" in the chat is enough for
that, with every AI. In case you forget, it is also told by itself:

- **Claude Code** with your next message, whatever you write: a hook adds a note to it.
- **GitHub Copilot and Ollama models** with the result of their next command in SolidCraft, the
  slicer or the stress check. If the message needs none of these, nothing tells them, so mention
  your feedback.

The note names the project:

```
The user left feedback on the design in the SolidCraft panel that you have not seen yet:
- cable-comb: 1 item, pending_feedback with project "/config/workspace/cable-comb"
Call the tool pending_feedback of the MCP server "review" before anything else: it returns their
comments and the pictures they marked.
```

The AI then calls `pending_feedback` and receives the same kind of answer as above, with the marked
pictures. In the chat it looks like this:

<img src="images/chat-feedback.png" alt="Chat: after the message See my feedback, please, the AI fetches the feedback and adds the chamfer" width="480">

It also works in a new chat: that chat does not know the earlier conversation, but gets
your comments, marks and pictures.

The chat pictures come from a demo: the tool calls, their results and the changes to the part are
real, but the AI's sentences were scripted. Yours will be worded differently.

### Good to know

- **Each review is handed over once.** To refer to it again in another chat, name its file in the
  `reviews/` folder, for example "read reviews/2026-12-23_164550.md and look at the pictures".
- **The right chat gets it.** A chat started in a project's folder hears only of that project's
  feedback and of feedback that belongs to no project. A chat started in the workspace folder hears
  of all and should fetch only that of the project it is about.
- **You can stop the AI while it waits.** The review stays open in the panel. When you answer it,
  write "see my feedback".

## Several projects at once

As soon as there is more than one project, a **Project** list appears at the top of the panel.
Steps, pictures, comments and reviews are those of the project chosen there.

<img src="images/projects.png" alt="Project list showing wall-hook with the note: review wanted, below it the design WallHook.sc and the note that hardware/DrillJig.sc changed too" width="420">

Choosing a project also opens its design in the SolidCraft window, in its newest version. **Design** below
it says which one: the main file named in the project's `AGENTS.md`, else the newest in its folder.
Choose another design there to look at a single part or a gauge; the panel remembers it for the project.
If the AI saves another design of the project meanwhile, e.g. the jig instead of the product, the window stays
where it is and the panel names it under *Also changed*; click it to see it. During a review the window shows the
design the review is about.

**Show** brings the design back to the front whenever the window shows something else.

With **Follow the work** switched on, the panel and the window go to the project the AI is working on. Choosing
a project by hand switches it off. A review for another project then only shows a message; its button
*Show* takes you there.

A project that waits for you is marked "review wanted". You can answer open reviews in any order,
and what you have typed is kept when you switch.

A project is the nearest folder with a Git repository of its own. Without one it is the nearest
folder with an `AGENTS.md` or `CLAUDE.md`, and without that the first folder in the workspace.

All chats share one SolidCraft app. Do not let two of them work on the same project at the same time.

## Where reviews are kept

Each review is saved in the `reviews/` folder of its project: a Markdown file with the verdict, your
comments and marks, and the pictures next to it. The folder is not kept under Git, just like preview
pictures, measuring sheets and check results: these are working states. The AI writes what you decided into the
project's `AGENTS.md`, which is. How to take such files out of an older project is in the skill `new-project`.

## Settings

In the web console's settings, search for "SolidCraft":

| Setting | Default | Meaning |
|---|---|---|
| `solidcraft.openDesktopOnStart` | on | Open the SolidCraft desktop as a tab when the console starts |
| `solidcraft.desktopPort` | 3000 | Port of the desktop inside the container. Leave it as it is unless you changed the image |

## Problems

| What you see | What to do |
|---|---|
| No steps appear while the AI works | Start a new chat; one that ran before a container update does not report its steps. In the VS Code chat, restart the servers with *MCP: List Servers* from the command palette |
| "Could not capture the view" | SolidCraft is closed or has no design open. Start it from the desktop's right-click menu and open the design |
| The SolidCraft window shows an empty or another design | Press *Show* next to **Design** in the panel. "SolidCraft is not running": start it from the desktop's right-click menu |
| The panel is missing | The web console is in restricted mode (note at the top): choose *Manage*, then *Trust* |
| The SolidCraft tab stays black | Close the tab and press *Open SolidCraft* |
| "Feedback waiting" does not go away | Write "see my feedback" in the chat. If it stays, the chat belongs to another project: write in one started in this project or in the workspace folder |
| "This review is no longer open" | It was answered in another window, or the AI has asked again. Answer the new request |

The reference for the server behind the panel, including the rules for the AI, is
[GUIDE.md](../rootfs/opt/review-mcp/GUIDE.md).
