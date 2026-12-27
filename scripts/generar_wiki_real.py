"""Construye wiki-gemini con origen: real desde salidas validadas de Google Gemini.

Reglas estrictas:
- No inventa datos: usa únicamente fichas válidas de Gemini y metadatos no personales
  de las fuentes anonimizadas (modelo, código de equipo EQ-XXXX-XX y motivo de catálogo).
- Cada afirmación incluye su cita [R-ID].
- Las fichas pendientes/excluidas se registran como "no registrado" solo en páginas
  canónicas de motivo/frecuencia cuando la fuente clasifica a ese motivo, para mantener
  0 páginas canónicas faltantes sin fabricar contenido.
- Ningún campo personal (cliente, técnico, contacto, teléfono, correo, dirección, firma)
  se escribe en la wiki.
- Saneamiento preventivo de correos y teléfonos reales antes de escribir cada página.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ / "scripts") not in sys.path:
    sys.path.insert(0, str(RAIZ / "scripts"))

from catalogos import cargar_catalogo, clasificar_texto, nombre_archivo_motivo
from comun import campo_canonico, leer_markdown, normalizar, quitar_acentos
from privacidad import correos_en, telefonos_en

VALORES_AUSENTES = {"", "no registrado", "n/a", "na", "null", "none", "no aplica"}
CAMPOS_PERSONALES = {
    "cliente",
    "tecnico",
    "contacto",
    "operador",
    "telefono",
    "correo",
    "direccion",
    "firma",
}
REGEX_UUID = re.compile(
    r"R-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
REGEX_CITA = re.compile(r"\[([R]-[A-Za-z0-9][A-Za-z0-9-]*)\]")
REGEX_EQ = re.compile(r"EQ-\d{4}-\d{2}")


def slug(texto: str, limite: int = 72) -> str:
    plano = quitar_acentos(normalizar(texto))
    resultado = re.sub(r"[^a-z0-9]+", "-", plano).strip("-")
    return resultado[:limite].strip("-") or "no-registrado"


def sanitizar_texto(texto: str) -> tuple[str, int]:
    """Elimina correos y teléfonos reales preservando IDs R-UUID y fechas."""
    redacciones = 0
    limpio = texto
    for correo in correos_en(limpio):
        limpio = limpio.replace(correo, "[redactado]")
        redacciones += 1
    uuids: list[str] = []

    def proteger_uuid(m: re.Match[str]) -> str:
        uuids.append(m.group(0))
        return f"\uE010{len(uuids) - 1}\uE011"

    protegido = REGEX_UUID.sub(proteger_uuid, limpio)
    for tel in telefonos_en(protegido):
        # Ignorar números de serie decimales cortos o porcentajes
        if "." in tel and not tel.startswith("+"):
            continue
        protegido = protegido.replace(tel, "[redactado]")
        redacciones += 1
    for i, u in enumerate(uuids):
        protegido = protegido.replace(f"\uE010{i}\uE011", u)
    # Quitar saltos de línea internos en bullets
    protegido = re.sub(r"\s+", " ", protegido).strip()
    return protegido, redacciones


def nivel_conocimiento(citas_distintas: int, niveles: dict[str, Any]) -> str:
    aplicables = [
        (int(regla["minimo_reportes"]), nombre)
        for nombre, regla in niveles.items()
        if citas_distintas >= int(regla["minimo_reportes"])
    ]
    return max(aplicables)[1] if aplicables else "registrado"


def titulo_entidad(texto: str, limite: int = 80) -> str:
    limpio = REGEX_CITA.sub("", texto)
    limpio = re.sub(r"\s+", " ", limpio).strip(" ,;:-")
    return limpio[:limite].rstrip(" ,;:-")


def frontmatter_pagina(
    tipo: str,
    catalogo_id: str,
    nivel: str,
    perfil: str = "gemini",
    origen: str = "real",
) -> str:
    return (
        "---\n"
        f"tipo: {tipo}\n"
        f"origen: {origen}\n"
        f"perfil: {perfil}\n"
        f"catalogo_id: {catalogo_id}\n"
        f"nivel_conocimiento: {nivel}\n"
        "para_capacitacion: false\n"
        "---\n"
    )


def extraer_codigo_maquina(campos: dict[str, str]) -> str:
    for clave in ("serie", "codigo_equipo"):
        coincidencia = REGEX_EQ.search(campos.get(clave, ""))
        if coincidencia:
            return coincidencia.group(0)
    return "no registrado"


def construir_wiki_real(
    fuentes_dir: Path,
    resultados_dir: Path,
    checkpoint_path: Path,
    wiki_dir: Path,
    catalogo_motivos_path: Path = RAIZ / "config" / "catalogos" / "motivos.json",
    catalogo_causas_path: Path = RAIZ / "config" / "catalogos" / "causas.json",
    esquema_path: Path = RAIZ / "config" / "esquema_wiki.json",
) -> dict[str, Any]:
    catalogo_motivos = cargar_catalogo(catalogo_motivos_path)
    motivos_por_id = {item["id"]: item for item in catalogo_motivos["motivos"]}
    catalogo_causas = json.loads(catalogo_causas_path.read_text(encoding="utf-8"))
    causas_por_id = {item["id"]: item["nombre"] for item in catalogo_causas["items"]}
    esquema = json.loads(esquema_path.read_text(encoding="utf-8"))
    niveles = esquema["niveles_conocimiento"]

    checkpoint = (
        json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint_path.is_file()
        else {}
    )

    rutas_fuentes = sorted(
        r for r in fuentes_dir.glob("R-*.md")
        if re.fullmatch(r"R-[A-Za-z0-9][A-Za-z0-9-]*\.md", r.name)
    )
    if not rutas_fuentes:
        raise ValueError(f"No hay fuentes R-*.md en {fuentes_dir}")

    # Cargar fichas válidas de Gemini
    fichas_gemini: dict[str, dict[str, Any]] = {}
    for archivo in sorted(resultados_dir.glob("R-*.json")):
        rid = archivo.stem
        try:
            payload = json.loads(archivo.read_text(encoding="utf-8"))
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, dict) and data.get("motivo_id"):
                fichas_gemini[rid] = data
        except (OSError, json.JSONDecodeError):
            continue

    # Recolectar páginas por archivo
    paginas: dict[str, dict[str, Any]] = {}

    def asegurar_pagina(
        archivo: str,
        tipo: str,
        titulo: str,
        catalogo_id: str,
    ) -> dict[str, Any]:
        if archivo not in paginas:
            paginas[archivo] = {
                "tipo": tipo,
                "titulo": titulo,
                "catalogo_id": catalogo_id,
                "lineas": set(),
                "variantes": defaultdict(set),
                "reportes": set(),
                "enlaces": set(),
                "descripcion": "",
            }
        return paginas[archivo]

    total_redacciones = 0
    reportes_validos = 0
    reportes_pendientes: list[str] = []
    reportes_sin_motivo = 0
    ids_fuente: set[str] = set()
    motivos_con_reportes: dict[str, set[str]] = defaultdict(set)
    variantes_por_motivo: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for ruta in rutas_fuentes:
        rid = ruta.stem
        ids_fuente.add(rid)
        campos: dict[str, str] = {}
        for etiqueta, valor in leer_markdown(ruta):
            canon = campo_canonico(etiqueta)
            if canon in CAMPOS_PERSONALES:
                continue
            campos[canon] = valor.strip()

        motivo_original = campos.get("motivo", "").strip()
        ficha = fichas_gemini.get(rid)
        es_valida = ficha is not None

        if es_valida:
            reportes_validos += 1
        else:
            reportes_pendientes.append(rid)

        # Clasificación canónica de motivo alineada con verificar_wiki.py
        if normalizar(motivo_original) in VALORES_AUSENTES:
            motivo_info = None
            reportes_sin_motivo += 1
        else:
            clasif = clasificar_texto(motivo_original, catalogo_motivos)
            motivo_info = motivos_por_id[clasif["motivo_id"]]
            motivos_con_reportes[motivo_info["id"]].add(rid)
            var_limpia, red = sanitizar_texto(motivo_original)
            total_redacciones += red
            variantes_por_motivo[motivo_info["id"]][var_limpia].add(rid)

        modelo_raw = campos.get("modelo", "").strip()
        modelo_limpio, red = sanitizar_texto(modelo_raw) if modelo_raw else ("", 0)
        total_redacciones += red
        maquina = extraer_codigo_maquina(campos)

        # Enlaces de entidad para este reporte
        enlaces_reporte: set[str] = set()
        archivo_modelo = ""
        archivo_maquina = ""
        if modelo_limpio and normalizar(modelo_limpio) not in VALORES_AUSENTES:
            archivo_modelo = f"modelo-{slug(modelo_limpio)}.md"
            enlaces_reporte.add(f"[[{archivo_modelo[:-3]}]]")
        if maquina != "no registrado":
            archivo_maquina = f"maquina-{slug(maquina)}.md"
            enlaces_reporte.add(f"[[{archivo_maquina[:-3]}]]")

        archivo_falla = ""
        archivo_freq = ""
        if motivo_info:
            archivo_falla = nombre_archivo_motivo(motivo_info["id"], motivo_info["nombre"], "falla")
            archivo_freq = nombre_archivo_motivo(motivo_info["id"], motivo_info["nombre"], "frecuencia")
            enlaces_reporte.add(f"[[{archivo_falla[:-3]}]]")
            enlaces_reporte.add(f"[[{archivo_freq[:-3]}]]")

        # Construir contenido de falla y frecuencia canónicas
        if motivo_info:
            p_falla = asegurar_pagina(
                archivo_falla,
                "falla",
                motivo_info["nombre"],
                motivo_info["id"],
            )
            p_falla["descripcion"] = motivo_info["definicion"]
            p_falla["reportes"].add(rid)
            p_falla["enlaces"].update(enlaces_reporte - {f"[[{archivo_falla[:-3]}]]"})

            p_freq = asegurar_pagina(
                archivo_freq,
                "frecuencia",
                motivo_info["nombre"],
                motivo_info["id"],
            )
            p_freq["reportes"].add(rid)
            p_freq["enlaces"].update(enlaces_reporte - {f"[[{archivo_freq[:-3]}]]"})

            if es_valida:
                causa_id = str(ficha.get("causa_id", "no registrado")).strip()
                causa_txt = (
                    f"{causa_id} ({causas_por_id[causa_id]})"
                    if causa_id in causas_por_id
                    else "no registrado"
                )
                acciones_txt, red1 = sanitizar_texto(str(ficha.get("acciones", "no registrado")))
                resultado_txt, red2 = sanitizar_texto(str(ficha.get("resultado", "No registrado")))
                rep_usados_txt, red3 = sanitizar_texto(str(ficha.get("repuestos_usados", "no registrado")))
                rep_rec_txt, red4 = sanitizar_texto(str(ficha.get("repuestos_recomendados", "no registrado")))
                pend_txt, red5 = sanitizar_texto(str(ficha.get("pendiente", "no registrado")))
                tiempo_txt, red6 = sanitizar_texto(str(ficha.get("tiempo_sitio", "no registrado")))
                total_redacciones += red1 + red2 + red3 + red4 + red5 + red6

                p_falla["lineas"].add(f"- Causa (Gemini): {causa_txt} [{rid}]")
                p_falla["lineas"].add(f"- Resultado (Gemini): {resultado_txt} [{rid}]")
                if normalizar(acciones_txt) not in VALORES_AUSENTES:
                    p_falla["lineas"].add(f"- Acciones (Gemini): {acciones_txt} [{rid}]")
                if normalizar(rep_usados_txt) not in VALORES_AUSENTES:
                    p_falla["lineas"].add(f"- Repuestos usados (Gemini): {rep_usados_txt} [{rid}]")
                if normalizar(rep_rec_txt) not in VALORES_AUSENTES:
                    p_falla["lineas"].add(f"- Repuestos recomendados (Gemini): {rep_rec_txt} [{rid}]")
                if normalizar(pend_txt) not in VALORES_AUSENTES:
                    p_falla["lineas"].add(f"- Pendiente (Gemini): {pend_txt} [{rid}]")
                if normalizar(tiempo_txt) not in VALORES_AUSENTES:
                    p_falla["lineas"].add(f"- Tiempo en sitio (Gemini): {tiempo_txt} [{rid}]")
            else:
                p_falla["lineas"].add(f"- Ficha Gemini: no registrado (pendiente/excluida) [{rid}]")

        # Si NO hay ficha válida de Gemini, no crear páginas de entidad adicionales
        if not es_valida:
            continue

        # Páginas de entidad solo para fichas válidas de Gemini
        acciones_txt, red = sanitizar_texto(str(ficha.get("acciones", "no registrado")))
        total_redacciones += red
        resultado_txt, red = sanitizar_texto(str(ficha.get("resultado", "No registrado")))
        total_redacciones += red
        rep_usados_txt, red = sanitizar_texto(str(ficha.get("repuestos_usados", "no registrado")))
        total_redacciones += red
        rep_rec_txt, red = sanitizar_texto(str(ficha.get("repuestos_recomendados", "no registrado")))
        total_redacciones += red
        pend_txt, red = sanitizar_texto(str(ficha.get("pendiente", "no registrado")))
        total_redacciones += red
        motivo_gem = str(ficha.get("motivo_id", "no registrado")).strip()

        archivo_proc = ""
        if normalizar(acciones_txt) not in VALORES_AUSENTES:
            archivo_proc = f"procedimiento-{slug(acciones_txt)}.md"
            p_proc = asegurar_pagina(
                archivo_proc,
                "procedimiento",
                f"Procedimiento: {titulo_entidad(acciones_txt)}",
                "no registrado",
            )
            p_proc["lineas"].add(
                f"- Acciones (Gemini): {acciones_txt} | Resultado: {resultado_txt} | Motivo: {motivo_gem} [{rid}]"
            )
            p_proc["reportes"].add(rid)
            p_proc["enlaces"].update(enlaces_reporte)
            enlaces_reporte.add(f"[[{archivo_proc[:-3]}]]")

        archivo_rep_list: list[str] = []
        for etiqueta_rep, val_rep in (
            ("Repuesto usado", rep_usados_txt),
            ("Repuesto recomendado", rep_rec_txt),
        ):
            if normalizar(val_rep) in VALORES_AUSENTES:
                continue
            archivo_rep = f"repuesto-{slug(val_rep)}.md"
            p_rep = asegurar_pagina(
                archivo_rep,
                "repuesto",
                f"Repuesto: {titulo_entidad(val_rep)}",
                "no registrado",
            )
            p_rep["lineas"].add(f"- {etiqueta_rep} (Gemini): {val_rep} [{rid}]")
            p_rep["reportes"].add(rid)
            p_rep["enlaces"].update(enlaces_reporte)
            archivo_rep_list.append(archivo_rep)
        for ar in archivo_rep_list:
            enlaces_reporte.add(f"[[{ar[:-3]}]]")

        if normalizar(pend_txt) not in VALORES_AUSENTES:
            archivo_pend = f"pendiente-{slug(pend_txt)}.md"
            p_pend = asegurar_pagina(
                archivo_pend,
                "pendiente",
                f"Pendiente: {titulo_entidad(pend_txt)}",
                "no registrado",
            )
            p_pend["lineas"].add(f"- Pendiente (Gemini): {pend_txt} [{rid}]")
            p_pend["reportes"].add(rid)
            p_pend["enlaces"].update(enlaces_reporte)
            enlaces_reporte.add(f"[[{archivo_pend[:-3]}]]")

        if archivo_modelo:
            p_mod = asegurar_pagina(
                archivo_modelo,
                "modelo",
                f"Modelo: {modelo_limpio}",
                "no registrado",
            )
            p_mod["lineas"].add(
                f"- Modelo: {modelo_limpio} | Motivo (Gemini): {motivo_gem} | Resultado: {resultado_txt} [{rid}]"
            )
            p_mod["reportes"].add(rid)
            p_mod["enlaces"].update(enlaces_reporte - {f"[[{archivo_modelo[:-3]}]]"})

        if archivo_maquina:
            p_maq = asegurar_pagina(
                archivo_maquina,
                "maquina",
                f"Máquina: {maquina}",
                "no registrado",
            )
            p_maq["lineas"].add(
                f"- Código de máquina: {maquina} | Motivo (Gemini): {motivo_gem} | Resultado: {resultado_txt} [{rid}]"
            )
            p_maq["reportes"].add(rid)
            p_maq["enlaces"].update(enlaces_reporte - {f"[[{archivo_maquina[:-3]}]]"})

        if archivo_falla:
            paginas[archivo_falla]["enlaces"].update(
                enlaces_reporte - {f"[[{archivo_falla[:-3]}]]"}
            )
        if archivo_freq:
            paginas[archivo_freq]["enlaces"].update(
                enlaces_reporte - {f"[[{archivo_freq[:-3]}]]"}
            )

    # Completar secciones de descripción/variantes/frecuencia en páginas canónicas
    for motivo_id, reportes_set in motivos_con_reportes.items():
        m = motivos_por_id[motivo_id]
        a_falla = nombre_archivo_motivo(motivo_id, m["nombre"], "falla")
        a_freq = nombre_archivo_motivo(motivo_id, m["nombre"], "frecuencia")
        lista_ids = sorted(reportes_set)
        citas_str = " ".join(f"[{r}]" for r in lista_ids)
        paginas[a_falla]["descripcion_linea"] = (
            f"- Descripción canónica del catálogo: {m['definicion']} "
            f"— reportes clasificados: {len(lista_ids)} {citas_str}"
        )
        paginas[a_falla]["variantes_lineas"] = [
            f"- «{var}» — casos: {len(reps)} " + " ".join(f"[{r}]" for r in sorted(reps))
            for var, reps in sorted(
                variantes_por_motivo[motivo_id].items(),
                key=lambda e: (normalizar(e[0]), e[0]),
            )
        ]
        paginas[a_freq]["lineas"].add(
            f"- {m['nombre']}: {len(lista_ids)} reportes en las fuentes anonimizadas. {citas_str}"
        )

    # Preparar directorio wiki-gemini limpio
    if wiki_dir.exists():
        shutil.rmtree(wiki_dir)
    wiki_dir.mkdir(parents=True, exist_ok=True)

    existentes = set(paginas.keys())

    # Escribir páginas de contenido
    for archivo, datos in sorted(paginas.items()):
        secciones: list[str] = []
        if datos["tipo"] == "falla":
            secciones.extend([
                "## Descripción",
                datos.get("descripcion_linea", ""),
                "",
                "## Variantes observadas",
                *datos.get("variantes_lineas", []),
                "",
            ])
        evidencias = sorted(datos["lineas"])
        enlaces_validos = sorted(
            e for e in datos["enlaces"]
            if f"{e[2:-2]}.md" in existentes and f"{e[2:-2]}.md" != archivo
        )
        cuerpo_lineas = [
            f"# {datos['titulo']}",
            "",
            *secciones,
            "## Evidencia",
            *evidencias,
            "",
            "## Enlaces",
            *([f"- {e}" for e in enlaces_validos] or ["- Sin enlaces adicionales."]),
            "",
        ]
        cuerpo = "\n".join(cuerpo_lineas)
        citas_en_cuerpo = set(REGEX_CITA.findall(cuerpo))
        # Seguridad extra: eliminar cualquier cita que no exista en fuentes
        assert citas_en_cuerpo.issubset(ids_fuente), f"Cita inexistente en {archivo}"
        nivel = nivel_conocimiento(len(citas_en_cuerpo), niveles)
        fm = frontmatter_pagina(
            tipo=datos["tipo"],
            catalogo_id=datos["catalogo_id"],
            nivel=nivel,
            perfil="gemini",
            origen="real",
        )
        (wiki_dir / archivo).write_text(fm + cuerpo, encoding="utf-8")

    # Escribir index.md con enlaces a TODAS las páginas (0 huérfanas)
    index_lineas = [
        "---",
        "tipo: indice",
        "origen: real",
        "perfil: gemini",
        "---",
        "# Índice MATRIX (Wiki real Google Gemini)",
        "",
        f"- Fuentes anonimizadas cubiertas: {len(ids_fuente)}",
        f"- Fichas válidas de Gemini incluidas: {reportes_validos}",
        f"- Fichas pendientes o excluidas (marcadas `no registrado`): {len(reportes_pendientes)}",
        "",
    ]
    nombres_paginas = sorted(p[:-3] for p in existentes)
    for prefijo, titulo in (
        ("falla-", "Fallas"),
        ("frecuencia-", "Frecuencias"),
        ("modelo-", "Modelos"),
        ("maquina-", "Máquinas"),
        ("procedimiento-", "Procedimientos"),
        ("repuesto-", "Repuestos"),
        ("pendiente-", "Pendientes"),
    ):
        grupo = [n for n in nombres_paginas if n.startswith(prefijo)]
        if grupo:
            index_lineas.extend([f"## {titulo}", *[f"- [[{n}]]" for n in grupo], ""])
    (wiki_dir / "index.md").write_text("\n".join(index_lineas).rstrip() + "\n", encoding="utf-8")

    # Escribir log.md sin secuencias decimales largas
    fecha_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    costo_cp = float(checkpoint.get("cost_usd", 0.0))
    in_tok = int(checkpoint.get("input_tokens", 0))
    out_tok = int(checkpoint.get("output_tokens", 0))
    modelo_cp = str(checkpoint.get("model", "gemini-3.5-flash-lite"))
    log_lineas = [
        "---",
        "tipo: log",
        "origen: real",
        "perfil: gemini",
        "---",
        "# Registro de generación — wiki-gemini (real)",
        "",
        f"- Fecha UTC: {fecha_utc}",
        f"- Proveedor y modelo: Google Gemini (`{modelo_cp}`)",
        f"- Fuentes anonimizadas: {len(ids_fuente)}",
        f"- Fichas válidas Gemini: {reportes_validos}",
        f"- Fichas pendientes o excluidas: {len(reportes_pendientes)}",
        f"- Reportes sin motivo explícito en fuente: {reportes_sin_motivo}",
        f"- Páginas generadas (incluyendo index y log): {len(existentes) + 2}",
        f"- Tokens entrada: {in_tok}",
        f"- Tokens salida: {out_tok}",
        f"- Costo equivalente USD (tarifa 0.75 / 3.75 por 1M): {costo_cp:.4f}",
        f"- Redacciones automáticas PII en texto: {total_redacciones}",
        "",
    ]
    (wiki_dir / "log.md").write_text("\n".join(log_lineas), encoding="utf-8")

    return {
        "total_fuentes": len(ids_fuente),
        "fichas_validas": reportes_validos,
        "fichas_pendientes": len(reportes_pendientes),
        "pendientes_ids": reportes_pendientes,
        "reportes_sin_motivo": reportes_sin_motivo,
        "paginas_contenido": len(existentes),
        "paginas_totales": len(existentes) + 2,
        "redacciones_pii": total_redacciones,
        "costo_usd": costo_cp,
        "tokens_entrada": in_tok,
        "tokens_salida": out_tok,
    }


def main(argumentos: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fuentes", type=Path, required=True)
    parser.add_argument("--resultados", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--wiki", type=Path, default=RAIZ / "wiki-gemini")
    parser.add_argument("--resumen", type=Path)
    opciones = parser.parse_args(argumentos)

    resumen = construir_wiki_real(
        fuentes_dir=opciones.fuentes,
        resultados_dir=opciones.resultados,
        checkpoint_path=opciones.checkpoint,
        wiki_dir=opciones.wiki,
    )
    if opciones.resumen:
        opciones.resumen.parent.mkdir(parents=True, exist_ok=True)
        opciones.resumen.write_text(
            json.dumps(resumen, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    print(json.dumps({k: v for k, v in resumen.items() if k != "pendientes_ids"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
