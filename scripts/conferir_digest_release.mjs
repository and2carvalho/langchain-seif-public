// Referência independente do perfil de RFC 8785, para releases de conformidade.
import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";

function canonico(valor) {
  if (Array.isArray(valor)) return "[" + valor.map(canonico).join(",") + "]";
  if (valor !== null && typeof valor === "object") {
    return "{" + Object.keys(valor).sort().map(
      chave => JSON.stringify(chave) + ":" + canonico(valor[chave])
    ).join(",") + "}";
  }
  if (typeof valor === "number" && !Number.isSafeInteger(valor)) {
    throw new Error("Número fora do perfil");
  }
  return JSON.stringify(valor);
}

for (const caminho of process.argv.slice(2)) {
  const {digest, ...manifesto} = JSON.parse(readFileSync(caminho, "utf8"));
  const calculado = "sha256:" + createHash("sha256").update(canonico(manifesto)).digest("hex");
  if (calculado !== digest) throw new Error(caminho + " diverge: " + calculado);
  console.log(caminho, calculado);
}
