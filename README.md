# El Entramado

**[entramado.org](https://entramado.org)** — una cronología de titulares de prensa y una lista de
documentos oficiales sobre causas judiciales de relevancia política en España. El sitio solo
republica: cada titular es el del medio, tal cual, enlazado a su pieza; cada documento enlaza a su
fuente oficial. No hay resúmenes propios, fichas de personas ni valoraciones.

> **Presunción de inocencia.** Cada titular es del medio que lo publica y refleja lo publicado en
> su fecha; la situación procesal puede haber cambiado después. Aparecer en uno no es una
> declaración de culpabilidad.

Contacto, rectificaciones y retiradas: `contacto@entramado.org`
(ver el [aviso legal](https://entramado.org/aviso-legal)).

## Qué hay en este repositorio

| Ruta | Contenido |
|---|---|
| `datos/feed.yaml` | La cronología: fecha, titular literal, medio y enlace de cada pieza. |
| `datos/medios.yaml` | Los dominios de los que se admiten enlaces. |
| `datos/documentos.yaml` | Documentos oficiales, enlazados a su fuente. |
| `datos/excepciones.yaml` | Titulares literales que el escáner confunde con un domicilio o una matrícula, aprobados uno a uno. |
| `web/` | El sitio (Next.js con exportación estática). |
| `scripts/` | Validación de los datos, control de enlaces y publicación. |
| `wrangler.jsonc` | Despliegue como ficheros estáticos en Cloudflare Workers. |

No hay servidor, base de datos ni API: el sitio es un conjunto de ficheros estáticos generado a
partir de `datos/`.

## Ejecutarlo en local

Requisitos: un clon git del repositorio, Node 22, Python 3.12 con PyYAML y Google Chrome (las
pruebas de navegador usan el Chrome instalado).

```bash
cd web && npm ci && cd ..
scripts/publicar.sh --sin-desplegar   # valida, escanea, construye y prueba
(cd web && npm start)                 # sirve web/out en local
```

`scripts/publicar.sh` es la única vía de publicación: valida el esquema cerrado de los datos,
busca identificadores personales en el árbol y en el texto mostrado, construye el sitio, comprueba
la lista cerrada de ficheros que se suben y pasa las pruebas de navegador. El despliegue lo hace
el CI al fusionar en `main`.

## Contribuir

**Lo que escribes en GitHub es público al instante y un pull request no se puede borrar.** Todo
lo que afecte a personas (rectificaciones, retiradas, propuestas de piezas) va por correo a
**contacto@entramado.org**, no por issues ni PRs. Por GitHub: código, documentación y errores
técnicos, sin datos personales ni acusaciones. Detalle en [`CONTRIBUTING.md`](./CONTRIBUTING.md);
vulnerabilidades, en privado según [`SECURITY.md`](./SECURITY.md). La participación se rige por el
[código de conducta](./CODE_OF_CONDUCT.md).

## Licencias

- **Código** — [GNU AGPL-3.0](./LICENSE).
- **Datos** — la selección y ordenación de `datos/` es
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); los titulares son de sus medios y
  los documentos de sus fuentes oficiales. Detalle en [`LICENSE-DATA`](./LICENSE-DATA).
