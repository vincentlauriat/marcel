# Basket — product requirements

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

| Feature | User benefit | Priority |
|---|---|---|
| Shared list | Everyone sees what to buy | P0 |
| Live updates | No item bought twice | P0 |
| Family invite | Set up a household in a minute | P1 |
| Purchase history | Add usual items quickly | P2 |

## User stories

- As a parent, I want to add an item, so that nobody forgets it.
- As a shopper, I want to see items ticked by others, so that I do not buy them twice.
- As a parent, I want to invite my family, so that we share one list.

## Acceptance criteria

- Given a household list, when I add "milk", then it appears in the list.
- Given two open phones, when one ticks an item, then the other shows it within 5 seconds.
- Given an invite link, when my child opens it, then they join the household.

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
