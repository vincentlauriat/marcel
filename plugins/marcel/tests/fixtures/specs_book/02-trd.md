# Basket — technical requirements

This document records the technical choices, so that the build does not rest on guesses.

## Platforms

Web, on recent iOS and Android browsers.

## Frontend and hosting

A small web app on a managed host.

## Backend and database

### Endpoints

Items and households, authenticated by session.

## Architecture

```mermaid
flowchart LR
  Phone --> Server
  Server --> Database
```

## Environments and release

```sh
# install and run locally
npm install && npm run dev
```
