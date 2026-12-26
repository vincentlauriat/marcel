# Basket — product requirements

This document says what Basket must do for a family and how we will know that it works.

## Product name and one-line pitch

Basket: the family shopping list that everyone sees at once.

## Target users

### Parents

They plan meals and buy most of the food.

### Teenagers

They add what they finished.

## Goal and success metric

5 households active every week, 3 months after launch.

## Main features

| Feature | ID | User benefit | Priority |
|---|---|---|---|
| Shared list | F1 | Everyone sees what to buy | P0 |
| Live updates | F2 | No item bought twice | P0 |
| Family invite | F3 | Set up a household in a minute | P1 |
| Purchase history | F4 | Add usual items quickly | P2 |

## User stories

- As a parent, I want to add an item, so that nobody forgets it (F1).
- As a shopper, I want to see items ticked by others, so that I do not buy them twice (F2).
- As a parent, I want to invite my family, so that we share one list (F3).

## Acceptance criteria

- Given a household list, when I add "milk", then it appears in the list (F1).
- Given two open phones, when one ticks an item, then the other shows it within 5 seconds (F2).
- Given an invite link, when my child opens it, then they join the household (F3).

## Out of scope for v1

Prices and recipes.

## Risks and dependencies

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Family stops using it | med | high | Keep adding an item to one tap |

## Open questions

1. Offline editing in v1? Recommended: no.

## Revision log

| Date | Change | Documents touched |
|---|---|---|
| 2026-12-01 | Initial version | all |
