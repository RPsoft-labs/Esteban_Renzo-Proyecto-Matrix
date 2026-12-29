## Desviaciones

- Por restricción de costos se utilizó únicamente el proveedor Gemini; no se usaron Claude ni DeepSeek.
- La prueba inicial real de Gemini no obtuvo una respuesta utilizable: terminó en timeout después de los reintentos con backoff configurados.
- El piloto real de Gemini y el cierre técnico quedaron completados y aprobados.
- No se registró costo real de API ni se mostraron datos facturables al usuario.
- El modelo y las tarifas finales usados por Gemini quedaron confirmados y aprobados.
- Las variantes T03 se ampliaron con mapeos exactos locales; los casos ambiguos permanecen en `MOT-31/otro` cuando no existe evidencia suficiente para asignarlos.
- La verificación de anonimización informó 392 coincidencias potenciales y requiere revisión humana antes de aprobar la publicación.
- Excepción aprobada y confirmada del verificador: se excluyen 248 coincidencias de máquina correspondientes a códigos, modelos o series técnicas confirmadas. No se excluyen nombres personales, teléfonos, correos ni contactos.
- En la cobertura de indicadores, confirmación manual: `sin_linea: 207`, `sin_tiempo: 1109` y `fecha_invalida: 8`. Estos huecos son información incompleta del dato fuente, no valores inferidos.
- Estado Gemini confirmado: la corrida real fue aprobada y el proveedor único es Gemini. Claude y DeepSeek quedaron descartados por costo.
- El borrador no contiene datos privados, nombres reales, teléfonos completos, direcciones, correos ni otros PII; toda referencia personal se mantiene fuera del repositorio público.
