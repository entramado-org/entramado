# Contribuir a El Entramado

El Entramado republica titulares de prensa enlazados a su medio y documentos oficiales enlazados
a su fuente. No publica textos propios sobre personas.

## Antes de nada: GitHub es público

Un issue o un pull request se ve al instante y un pull request no se puede borrar. **No escribas
en GitHub acusaciones, nombres de particulares ni datos personales**, tampoco en títulos,
comentarios, URLs, capturas o registros.

## Por correo: contacto@entramado.org

- **Rectificación o retirada** de un ítem publicado. Tiene prioridad sobre todo lo demás. Indica
  el enlace del ítem y el motivo; el procedimiento está en el
  [aviso legal](https://entramado.org/aviso-legal).
- **Errores de contenido**: un titular que ya no coincide con el del medio, un enlace roto, una
  fecha o un medio mal atribuidos.
- **Propuestas de piezas o documentos**: enlace a la pieza del medio o a la fuente oficial.

## Por GitHub

Código, documentación y errores técnicos del sitio. Antes de abrir un pull request:

```bash
cd web && npm ci && cd ..
scripts/publicar.sh --sin-desplegar
```

Debe terminar con código 0 (necesita Google Chrome instalado para las pruebas de navegador). Los cambios en `datos/` los hacen los mantenedores tras leer cada
pieza en su página.

## Qué entra en la cronología

- El titular es el de la página del medio, literal, con enlace a la pieza.
- Solo medios dados de alta en `datos/medios.yaml` y solo noticias sobre actos de un procedimiento
  judicial o parlamentario. No entran la opinión, los directos ni las notas de prensa.
- Ningún identificador personal (documentos de identidad, teléfonos, domicilios, cuentas).
- En caso de duda, la pieza no entra.

## Conducta

La participación se rige por el [código de conducta](./CODE_OF_CONDUCT.md).
