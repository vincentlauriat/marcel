# Basket — implementation plan

This document gives the build order, task by task, with a checkpoint after each step.

## Step 1, project setup

Estimated effort: 2 sessions (hypothesis).

| Task | Owner or agent | Inputs | Deliverable | Done criterion | Depends on |
|---|---|---|---|---|---|
| E1.1 Create the web project | agent | TRD | repository | app starts | — |
| E1.2 Set up deployment | agent | E1.1 | pipeline | a page is online | E1.1 |

### Checkpoint

Run the app and check the criteria.

## Step 2, data and authentication

Estimated effort: 2 sessions (hypothesis).

| Task | Owner or agent | Inputs | Deliverable | Done criterion | Depends on |
|---|---|---|---|---|---|
| E2.1 Create the database schema | agent | data model | migration | migration runs | E1.1 |
| E2.2 Sign-in by email link | agent | E2.1 | sign-in screen | a link signs in | E2.1 |

### Checkpoint

Run the app and check the criteria.

## Step 3, main user path

Estimated effort: 2 sessions (hypothesis).

| Task | Owner or agent | Inputs | Deliverable | Done criterion | Depends on |
|---|---|---|---|---|---|
| E3.1 Build the list screen (F1) | agent | E2.1 | list screen | an item can be added and ticked | E2.2 |
| E3.2 Push changes to open phones (F2) | agent | E3.1 | live channel | second phone updates in 5 s | E3.1 |

### Checkpoint

Run the app and check the criteria.

## Step 4, secondary features

Estimated effort: 2 sessions (hypothesis).

| Task | Owner or agent | Inputs | Deliverable | Done criterion | Depends on |
|---|---|---|---|---|---|
| E4.1 Create invite links (F3) | agent | E2.2 | invite screen | a link adds a member | E2.2 |
| E4.2 Show purchase history (F4) | agent | E3.1 | history screen | past items are listed | E3.1 |

### Checkpoint

Run the app and check the criteria.

## Traceability

| Feature | Priority | Screens (UserFlows) | Entities (DataModel, or "—" if none stored) | Tasks |
|---|---|---|---|---|
| Shared list | P0 | Sign-in, List | Household, Item | E2.1, E3.1 |
| Live updates | P0 | List | Item | E3.2 |
| Family invite | P1 | Invite, Sign-in | Household, Member | E2.2, E4.1 |
