# SIM · passerelle OPC UA locale

Ce prototype utilise uniquement la boucle locale et ne chiffre pas les échanges. Il ne doit pas être exposé au réseau d’une usine. Les variables OPC UA portent les champs sérialisés du cycle au format JSON. L’événement de fin de cycle transporte un instantané complet afin de ne pas mélanger deux cycles consécutifs.

Le [test HTTP](http.xml) vérifie que la réception de cet instantané entraîne une prédiction et une écriture dans le journal SQLite réel de C19. Il utilise un client ASGI en mémoire, sans transport OPC UA. Le test `test_opcua_integration` ([junit.xml](junit.xml)) a été exécuté le 2026-12-18 avec asyncua 2.2.0 : un cycle publié par le serveur OPC UA local arrive scoré dans le journal d’audit.

Avec un paquet actif et une API locale fraîchement démarrée, les commandes de démonstration sont les suivantes.

```sh
uv sync --locked --extra dev --extra industrial
uv run --extra industrial pytest -q tests/gateway
uv run --extra industrial python -m forge.gateway
```
