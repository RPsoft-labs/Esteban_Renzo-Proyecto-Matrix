"""Ejecuta las 1316 fichas anonimizadas con Gemini Standard y checkpoint."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[1]
FUENTE_JSONL = RAIZ / "salidas_batch_gemini_2026-12-22" / "lote_1316.jsonl"
SALIDA = RAIZ / "salidas_standard_gemini_2026-12-22"
RUTA_CONFIG_MODELOS = RAIZ / "config" / "modelos.json"
MODELO = "gemini-3.5-flash-lite"
TARIFA_ENTRADA_USD_M = 0.75
TARIFA_SALIDA_USD_M = 3.75
TOPE_USD = 5.00
ERRORES_CORTE = 15
EXHAUSTED_KEYS: set[str] = set()
EXHAUSTED_LOCK = threading.Lock()


def cargar_tarifa_gemini(ruta: Path = RUTA_CONFIG_MODELOS) -> tuple[str, float, float]:
    modelo = MODELO
    entrada = TARIFA_ENTRADA_USD_M
    salida = TARIFA_SALIDA_USD_M
    if ruta.is_file():
        config = json.loads(ruta.read_text(encoding="utf-8-sig"))
        proveedor = (config.get("proveedores") or {}).get("gemini") or {}
        if isinstance(proveedor.get("modelo_id"), str) and proveedor["modelo_id"].strip():
            modelo = proveedor["modelo_id"].strip().removeprefix("models/")
        tarifa = proveedor.get("tarifa") or {}
        if isinstance(tarifa.get("entrada_usd_por_millon_tokens"), (int, float)):
            entrada = float(tarifa["entrada_usd_por_millon_tokens"])
        if isinstance(tarifa.get("salida_usd_por_millon_tokens"), (int, float)):
            salida = float(tarifa["salida_usd_por_millon_tokens"])
    return modelo, entrada, salida

OBLIGATORIOS = {
    "motivo_id",
    "causa_id",
    "acciones",
    "resultado",
    "repuestos_usados",
    "repuestos_recomendados",
    "pendiente",
    "tiempo_sitio",
    "evidencias",
}

if str(RAIZ / "scripts") not in sys.path:
    sys.path.insert(0, str(RAIZ / "scripts"))

from catalogos import cargar_catalogo


def cargar_keys(ruta: Path) -> list[str]:
    claves: list[str] = []
    nombres_env: list[str] = []
    if ruta.is_file():
        for linea in ruta.read_text(encoding="utf-8").splitlines():
            linea = linea.strip()
            if not linea or linea.startswith("#") or "=" not in linea:
                continue
            clave, valor = linea.split("=", 1)
            clave = clave.strip()
            valor = valor.strip().strip("\"'")
            if clave.startswith("GEMINI_API_KEY"):
                os.environ.setdefault(clave, valor)
                if clave != "GEMINI_API_KEYS" and clave not in nombres_env:
                    nombres_env.append(clave)
    for nombre in sorted(
        set(nombres_env)
        | {k for k in os.environ if k.startswith("GEMINI_API_KEY") and k != "GEMINI_API_KEYS"}
    ):
        clave = os.environ.get(nombre, "").strip()
        if clave and clave not in claves:
            claves.append(clave)
    for clave in os.environ.get("GEMINI_API_KEYS", "").split(","):
        clave = clave.strip()
        if clave and clave not in claves:
            claves.append(clave)
    return claves


def guardar_json(path: Path, data: dict[str, Any]) -> None:
    temporal = path.with_suffix(path.suffix + ".tmp")
    temporal.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporal.replace(path)


def normalizar_y_validar_resultado(
    texto: str,
    catalogo_motivos: dict[str, Any],
    catalogo_causas: dict[str, Any],
    reporte_id: str = "",
) -> tuple[bool, str, dict[str, Any] | None]:
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as error:
        return False, f"JSON inválido: línea {error.lineno}, columna {error.colno}", None
    if not isinstance(datos, dict):
        return False, "La respuesta no es un objeto JSON.", None
    faltantes = sorted(OBLIGATORIOS - set(datos))
    if faltantes:
        return False, "Faltan campos: " + ", ".join(faltantes), None
    motivo = str(datos["motivo_id"]).strip()
    causa = str(datos["causa_id"]).strip()
    motivos = {item["id"] for item in catalogo_motivos["motivos"]}
    causas = {item["id"] for item in catalogo_causas["items"]}
    if motivo not in motivos | {"otro", "no registrado"}:
        return False, "motivo_id no pertenece al catálogo.", None
    if causa not in causas | {"no registrado"}:
        return False, "causa_id no pertenece al catálogo.", None
    datos["motivo_id"] = motivo
    datos["causa_id"] = causa
    if not isinstance(datos["evidencias"], dict):
        return False, "evidencias no es un objeto.", None
    evidencias = datos["evidencias"]
    patron_cita = re.compile(r"\[R-[A-Za-z0-9][A-Za-z0-9-]*\]")
    for campo in OBLIGATORIOS - {"evidencias"}:
        valor = datos[campo]
        if isinstance(valor, list):
            datos[campo] = ", ".join(str(item) for item in valor)
        elif isinstance(valor, (dict, bool)) or valor is None:
            return False, f"{campo} no es texto.", None
    for campo in OBLIGATORIOS - {"evidencias"}:
        valor = str(datos[campo]).strip()
        datos[campo] = valor
        cita = str(evidencias.get(campo, "")).strip()
        if valor.casefold() == "no registrado":
            evidencias[campo] = "no registrado"
            continue
        if (
            campo == "causa_id"
            and valor == "CAU-08"
            and cita.casefold() in {"", "no registrado"}
        ):
            datos["causa_id"] = "no registrado"
            evidencias["causa_id"] = "no registrado"
            continue
        if (
            campo == "resultado"
            and valor == "No registrado"
            and cita.casefold() in {"", "no registrado"}
        ):
            evidencias["resultado"] = "no registrado"
            continue
        if (
            campo == "motivo_id"
            and valor == "otro"
            and cita.casefold() in {"", "no registrado"}
        ):
            evidencias["motivo_id"] = "no registrado"
            continue
        if not cita:
            return False, f"cita inválida en evidencias.{campo}", None
        if reporte_id:
            ids_citados = set(re.findall(r"\[(R-[A-Za-z0-9][A-Za-z0-9-]*)\]", cita))
            if ids_citados - {reporte_id}:
                return False, f"cita fuera de reporte en evidencias.{campo}", None
            if reporte_id not in ids_citados:
                # Si el modelo citó un ID de catálogo ([CAU-XX]/[MOT-XX]) o cita textual
                # sin sufijo [R-ID] en campos de clasificación/estado, adjuntamos el ID
                # del propio reporte tras comprobar que no cita otro reporte.
                if campo in {"motivo_id", "causa_id", "resultado"} and cita.casefold() != "no registrado":
                    cita = f"{cita} [{reporte_id}]"
                else:
                    return False, f"cita inválida en evidencias.{campo}", None
        elif not patron_cita.search(cita):
            return False, f"cita inválida en evidencias.{campo}", None
        evidencias[campo] = cita
    return True, "OK", datos


def validar_resultado(
    texto: str,
    catalogo_motivos: dict[str, Any],
    catalogo_causas: dict[str, Any],
    reporte_id: str = "",
) -> tuple[bool, str]:
    valido, razon, _ = normalizar_y_validar_resultado(
        texto,
        catalogo_motivos,
        catalogo_causas,
        reporte_id=reporte_id,
    )
    return valido, razon


def llamada_standard(
    solicitud: dict[str, Any],
    key: str,
    timeout: int = 45,
    modelo: str = MODELO,
    tarifa_entrada_usd_m: float = TARIFA_ENTRADA_USD_M,
    tarifa_salida_usd_m: float = TARIFA_SALIDA_USD_M,
    keys: list[str] | None = None,
) -> tuple[str, int, int, float, str]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
    lista_claves = keys or [key]
    ultimo_error = ""
    max_intentos = max(8, len(lista_claves) * 3)
    for intento in range(max_intentos):
        with EXHAUSTED_LOCK:
            disponibles = [k for k in lista_claves if k not in EXHAUSTED_KEYS]
        if not disponibles:
            return "", 0, 0, 0.0, "all_keys_rpd_exhausted"
        clave_actual = disponibles[intento % len(disponibles)]
        headers = {"Content-Type": "application/json"}
        if clave_actual.startswith(("ya29.", "1//")):
            headers["Authorization"] = f"Bearer {clave_actual}"
        else:
            headers["x-goog-api-key"] = clave_actual
        req = urllib.request.Request(
            url,
            data=json.dumps(solicitud["request"], ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as respuesta:
                datos = json.loads(respuesta.read().decode("utf-8"))
            candidatos = datos.get("candidates") or []
            if not candidatos:
                return "", 0, 0, 0.0, "respuesta sin candidatos"
            partes = (candidatos[0].get("content") or {}).get("parts") or []
            texto = "".join(
                str(parte.get("text", ""))
                for parte in partes
                if isinstance(parte, dict)
            ).strip()
            usage = datos.get("usageMetadata") or {}
            entrada = int(usage.get("promptTokenCount", 0))
            salida = int(usage.get("candidatesTokenCount", 0))
            costo = (
                entrada / 1_000_000 * tarifa_entrada_usd_m
                + salida / 1_000_000 * tarifa_salida_usd_m
            )
            return texto, entrada, salida, costo, ""
        except urllib.error.HTTPError as error:
            detalle = ""
            try:
                detalle = error.read().decode("utf-8", errors="replace")
            except OSError:
                detalle = ""
            ultimo_error = f"HTTP {error.code}"
            if error.code == 429 and (
                "per day" in detalle.lower()
                or "perday" in detalle.lower()
                or "requests per day" in detalle.lower()
            ):
                with EXHAUSTED_LOCK:
                    EXHAUSTED_KEYS.add(clave_actual)
                continue
            if error.code in {401, 403} and (
                "api_key_invalid" in detalle.lower()
                or "service_blocked" in detalle.lower()
                or "permission_denied" in detalle.lower()
            ):
                with EXHAUSTED_LOCK:
                    EXHAUSTED_KEYS.add(clave_actual)
                continue
            if error.code not in {401, 403, 429, 500, 502, 503, 504} or intento == max_intentos - 1:
                return "", 0, 0, 0.0, ultimo_error
            retry_after = error.headers.get("Retry-After") if error.headers else None
            if retry_after:
                try:
                    time.sleep(min(20.0, float(retry_after)))
                    continue
                except ValueError:
                    pass
        except (urllib.error.URLError, TimeoutError):
            ultimo_error = "timeout_or_connection"
            if intento == max_intentos - 1:
                return "", 0, 0, 0.0, ultimo_error
        time.sleep(min(15, 1.0 * (1.6 ** min(intento, 6))))
    return "", 0, 0, 0.0, ultimo_error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--limite-usd", type=float, default=TOPE_USD)
    parser.add_argument("--jsonl", type=Path, default=FUENTE_JSONL)
    parser.add_argument("--salida", type=Path, default=SALIDA)
    parser.add_argument("--limite-reportes", type=int)
    opciones = parser.parse_args()
    if not 3 <= opciones.workers <= 5:
        print("Error: workers debe estar entre 3 y 5.", file=sys.stderr)
        return 1

    keys = cargar_keys(RAIZ / ".env")
    if not keys:
        print("Error: faltan claves GEMINI_API_KEY.", file=sys.stderr)
        return 1
    fuente_jsonl = opciones.jsonl
    salida = opciones.salida
    if not fuente_jsonl.is_file():
        print(f"Error: no existe el JSONL preparado: {fuente_jsonl}", file=sys.stderr)
        return 1

    solicitudes: list[dict[str, Any]] = []
    ids: list[str] = []
    with fuente_jsonl.open("r", encoding="utf-8") as archivo:
        for linea in archivo:
            solicitud = json.loads(linea)
            solicitudes.append(solicitud)
            ids.append(str(solicitud["key"]))
    if opciones.limite_reportes is not None:
        solicitudes = solicitudes[:opciones.limite_reportes]
        ids = ids[:opciones.limite_reportes]
    if opciones.limite_reportes is None:
        if len(solicitudes) != 1316 or len(set(ids)) != 1316:
            print("Error: el JSONL no contiene exactamente 1316 IDs únicos.", file=sys.stderr)
            return 1

    modelo_activo, tarifa_entrada, tarifa_salida = cargar_tarifa_gemini()
    salida.mkdir(parents=True, exist_ok=True)
    checkpoint_path = salida / "checkpoint.json"
    if checkpoint_path.is_file():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    else:
        checkpoint = {
            "model": modelo_activo,
            "tarifa_entrada_usd_por_millon": tarifa_entrada,
            "tarifa_salida_usd_por_millon": tarifa_salida,
            "limit_usd": opciones.limite_usd,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "reports": {},
        }
    checkpoint.setdefault("reports", {})

    catalogo_motivos = cargar_catalogo(RAIZ / "config/catalogos/motivos.json")
    catalogo_causas = json.loads(
        (RAIZ / "config/catalogos/causas.json").read_text(encoding="utf-8")
    )

    pendientes = [
        solicitud
        for solicitud in solicitudes
        if checkpoint["reports"].get(str(solicitud["key"]), {}).get("status") != "success"
    ]

    lock = threading.Lock()
    cost_acc = float(checkpoint.get("cost_usd", 0.0))
    input_acc = int(checkpoint.get("input_tokens", 0))
    output_acc = int(checkpoint.get("output_tokens", 0))
    consecutive_errors = 0
    processed = set(
        rid for rid, row in checkpoint["reports"].items()
        if row.get("status") in {"success", "invalid"}
    )
    start = time.monotonic()
    reintentos: list[dict[str, Any]] = []

    def ejecutar(solicitud: dict[str, Any]) -> dict[str, Any]:
        nonlocal cost_acc, input_acc, output_acc, consecutive_errors
        rid = str(solicitud["key"])
        offset = sum(ord(c) for c in rid) % len(keys)
        claves_rotadas = keys[offset:] + keys[:offset]
        texto, entrada, salida_tokens, costo, error = llamada_standard(
            solicitud,
            claves_rotadas[0],
            timeout=opciones.timeout,
            modelo=modelo_activo,
            tarifa_entrada_usd_m=tarifa_entrada,
            tarifa_salida_usd_m=tarifa_salida,
            keys=claves_rotadas,
        )
        valido = False
        razon = error
        datos = None
        if not error:
            valido, razon, datos = normalizar_y_validar_resultado(
                texto,
                catalogo_motivos,
                catalogo_causas,
                reporte_id=rid,
            )

        with lock:
            cost_acc += costo
            input_acc += entrada
            output_acc += salida_tokens
            if valido:
                status = "success"
                consecutive_errors = 0
            elif error:
                status = "error"
                consecutive_errors += 1
            else:
                status = "invalid"
                consecutive_errors = 0
            processed.add(rid)
            checkpoint["reports"][rid] = {
                "status": status,
                "attempts": int(checkpoint["reports"].get(rid, {}).get("attempts", 0)) + 1,
                "reason": razon,
                "input_tokens": entrada,
                "output_tokens": salida_tokens,
                "cost_usd": round(costo, 8),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            checkpoint["cost_usd"] = round(cost_acc, 8)
            checkpoint["input_tokens"] = input_acc
            checkpoint["output_tokens"] = output_acc
            guardar_json(checkpoint_path, checkpoint)
            if valido:
                (salida / "resultados").mkdir(parents=True, exist_ok=True)
                (salida / "resultados" / f"{rid}.json").write_text(
                    json.dumps({"reporte": rid, "data": datos}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            else:
                reintentos.append(solicitud)

        return {
            "rid": rid,
            "status": status,
            "valid": valido,
            "reason": razon,
            "input_tokens": entrada,
            "output_tokens": salida_tokens,
            "cost_usd": costo,
        }

    with ThreadPoolExecutor(max_workers=opciones.workers) as executor:
        future_to_rid = {
            executor.submit(ejecutar, solicitud): str(solicitud["key"])
            for solicitud in pendientes
        }
        for future in as_completed(future_to_rid):
            result = future.result()
            print(
                f"{result['rid']}: status={result['status']} "
                f"valid={result['valid']} cost_usd={result['cost_usd']:.8f}"
            )
            with lock:
                if result["reason"] == "all_keys_rpd_exhausted":
                    checkpoint["stop_reason"] = "all_keys_rpd_exhausted"
                    guardar_json(checkpoint_path, checkpoint)
                    for f in future_to_rid:
                        f.cancel()
                    break
                if cost_acc >= opciones.limite_usd:
                    checkpoint["stop_reason"] = "cost_limit"
                    guardar_json(checkpoint_path, checkpoint)
                    for f in future_to_rid:
                        f.cancel()
                    break
                if consecutive_errors >= ERRORES_CORTE:
                    checkpoint["stop_reason"] = "consecutive_errors"
                    guardar_json(checkpoint_path, checkpoint)
                    for f in future_to_rid:
                        f.cancel()
                    break

    reintento_path = salida / "reintento_pendiente.jsonl"
    with reintento_path.open("w", encoding="utf-8", newline="\n") as archivo:
        for solicitud in reintentos:
            archivo.write(json.dumps(solicitud, ensure_ascii=False) + "\n")

    total_success = sum(
        1 for row in checkpoint["reports"].values()
        if row.get("status") == "success"
    )
    invalid_or_error = sum(
        1 for row in checkpoint["reports"].values()
        if row.get("status") in {"invalid", "error"}
    )
    elapsed = time.monotonic() - start
    checkpoint["finished_at"] = datetime.now(timezone.utc).isoformat()
    checkpoint["processed"] = len(checkpoint["reports"])
    checkpoint["json_validos"] = total_success
    checkpoint["invalidos_o_errores"] = invalid_or_error
    checkpoint["cost_usd"] = round(cost_acc, 8)
    checkpoint["input_tokens"] = input_acc
    checkpoint["output_tokens"] = output_acc
    checkpoint["elapsed_seconds"] = round(elapsed, 3)
    guardar_json(checkpoint_path, checkpoint)

    print(
        f"procesados={len(processed)} json_validos={total_success} "
        f"invalidos_o_errores={invalid_or_error} "
        f"tokens_entrada={input_acc} tokens_salida={output_acc} "
        f"costo_real_usd={cost_acc:.8f} tiempo_total={elapsed:.3f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
