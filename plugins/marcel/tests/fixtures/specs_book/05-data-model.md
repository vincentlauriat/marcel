# Basket — data model

This document says what the app stores, how the records link and who may read them.

## Entities

- **Household** — a family sharing one list.
- **Member** — a person who belongs to a household.
- **Item** — something to buy, open or ticked.

## Tables

### items

| Field | Type |
|---|---|
| label | text |

## Relations

A household has many members and many items (F1, F3).

## Authorization rules

| Entity | Member |
|---|---|
| Household | read |
| Member | read, create |
| Item | read, create, update, delete |
