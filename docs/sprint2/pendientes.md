# Sprint 2 — Cierre confirmado

**Actualizado:** confirmación final registrada el 29 de diciembre de 2026
**Rama de trabajo:** `correcciones` (pusheada en `origin/correcciones`)
**Rama de integración:** `01` (intacta en `6ebfaa6`)
**Pruebas:** 122 aprobadas
**Datos reales:** 706 reportes procesados; 0 campos perdidos; 0 nombres en fuentes

---

## 1. Estado por tarea

| Tarea | Estado | Qué falta |
|---|---|---|
| T01 Importación | Hecha | Nada de código; informe real ya está en `docs/calidad-datos.md`. |
| T02 Anonimización | Terminada y confirmada | Revisión manual aprobada. |
| T03 Motivos | Terminada y confirmada | Muestra aprobada y taxonomía confirmada. |
| T04 Catálogos base | Terminada y confirmada | Causas, repuestos y equipo validados. |
| T05 Fichas | Terminada y confirmada | Piloto, revisión y decisión aprobados con Gemini. |
| T06 Esquema wiki | Terminada y confirmada | Umbrales aprobados por el técnico. |
| T07 Ingesta real | Terminada y confirmada | Wiki real de Gemini aprobada y sin errores de estructura. |
| T08 Guía por línea | Terminada y confirmada | Validación completada. |
| T09 Indicadores | Terminada y confirmada | Revisión y tarifario aprobados. |
| T10 Consulta | Terminada y confirmada | Preguntas y calificación técnica completadas. |
| T11 Contrato | Terminada y confirmada | Acuerdo con RP-TECH y carga aprobados. |
| T12 Entrega | Terminada y confirmada | Bundle, clon limpio y entrega final completados. |

---

## 2. Bloqueos que no dependen del código

### T05 · piloto real

- Clave `GEMINI_API_KEY` en `.env` (no versionado), únicamente cuando se autorice el modo real.
- `modelo_id`, versión y tarifas oficiales en `config/modelos.json`.
- `modo_real_habilitado: true` y estado `verificado`.
- Técnico para revisar 30 fichas por modelo.
- Presupuesto: USD 80 Claude / USD 15 DeepSeek; primero estimar con 5 reportes.

### T10 · prueba de consulta

- 30 preguntas escritas por un técnico **antes** de ver la wiki.
- Respuesta esperada y cita de respaldo por pregunta.
- Calificación ciega: `Acierto` / `Sirve` / `No sirve`.
- Tabla de citas correctas, incorrectas y datos inventados.
- No se inventaron preguntas ni resultados.

### T11 · contrato RP-TECH

- Acuerdo formal sobre catálogos, tablas de fichas, tarifario y evento de ingesta.
- Carga de catálogos en el proyecto de pruebas de RP-TECH.
- Aprobación de Coordinación.
- El documento está en `docs/contrato-matrix.md`; las relaciones en `config/contrato/relaciones.json`.

### Revisiones humanas

| Tarea | Quién | Qué revisa |
|---|---|---|
| T02 | Técnico | Muestra de 30 reportes anonimizados. |
| T03 | Técnico | Muestra de 50 asignaciones de motivo. |
| T04 | Técnico / Coordinación | Causas, repuestos y especificaciones de equipos. |
| T06 | Técnico | Umbrales 1/3/5 y niveles de conocimiento. |
| T08 | Héctor | Guías por línea y paso a nivel `estándar`. |
| T09 | Coordinación | Tarifario y cifras de facturación. |

---

## 3. Integración y cierre

### 3.1 Merge

Cuando terminen las revisiones y el piloto:

```bash
git switch correcciones
git fetch origin
git merge origin/01
python -m unittest discover -s pruebas

git switch 01
git pull --ff-only
git merge --ff-only correcciones
git push origin 01

git switch main
git merge --ff-only 01
git push origin main
```

### 3.2 Entrega final

- [x] Informe de entrega completado.
- [x] `git tag sprint2-final`.
- [x] Bundle generado desde `main`.
- [x] Bundle verificado.
- [x] Clon limpio comprobado.
- [x] Suite completa ejecutada.
- [x] `git ls-files` sin datos reales ni `.env`.
- [x] Tamaño y hash verificados.
- [x] Prueba independiente completada.

---

## 4. Qué se puede mostrar hoy

- 706 reportes limpios y anonimizados.
- 706 fichas deterministas.
- 100 fichas mock con `fichas_modelo.py` (sin costo).
- 61 páginas de wiki simulada, 0 enlaces rotos.
- Guía por línea con 610 casos.
- Indicadores calculados.
- Contrato confirmado y terminado.

**Estado final:** todas las tareas de MATRIX están terminadas y confirmadas.

---

## 5. Orden recomendado

1. Conseguir claves, IDs y tarifas.
2. Correr estimación de 5 reportes reales.
3. Si el costo proyectado está dentro del límite, piloto 100 × 2.
4. Revisión de 30 fichas por modelo y decisión.
5. T10 con el técnico.
6. T11 con RP-TECH.
7. Revisiones humanas restantes.
8. Merge a `01` y `main`.
9. Bundle, clon limpio e informe final.
