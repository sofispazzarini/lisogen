<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ok, type Esquemas } from '@/api/cliente'
import Alerta from '@/components/Alerta.vue'
import { mensajeDeError, usarAccion, usarCarga } from '@/utils/composables'
import { usd } from '@/utils/formato'

const route = useRoute()
const router = useRouter()
const { datos: pacientes } = usarCarga(() => ok(api.POST('/medico/pacientes/buscar', { body: { texto: '' } })))
const { datos: patologias } = usarCarga(() => ok(api.GET('/medico/patologias')))
const { enCurso, error, ejecutar } = usarAccion()

const form = reactive({
  paciente_id: route.query.paciente ? Number(route.query.paciente) : (null as number | null),
  patologia_ids: [] as number[],
  evalua_hallazgos_secundarios: false,
})
const manuales = ref('')
const sugeridos = ref<Record<number, Esquemas['GenesSugeridos']>>({})
const pendientes = reactive(new Set<number>())
const erroresGenes = ref<Record<number, string>>({})

/** E4 ep. 2: el sistema obtiene de la API de bioinformática los genes de cada Patología elegida. */
async function cargarGenes(ids: number[]): Promise<void> {
  await Promise.all(ids.map(async (id) => {
    if (sugeridos.value[id] || pendientes.has(id)) return
    pendientes.add(id)
    delete erroresGenes.value[id]
    try {
      sugeridos.value[id] = await ok(api.GET('/medico/patologias/{patologia_id}/genes', { params: { path: { patologia_id: id } } }))
    } catch (e) {
      erroresGenes.value[id] = mensajeDeError(e)
    } finally {
      pendientes.delete(id)
    }
  }))
}

watch(() => [...form.patologia_ids], cargarGenes)
const erroresSeleccionados = computed(() =>
  form.patologia_ids.filter((id) => erroresGenes.value[id]),
)

const genesApi = computed(() => [...new Set(form.patologia_ids.flatMap((id) => sugeridos.value[id]?.genes ?? []))])
const genesManuales = computed(() =>
  [...new Set(manuales.value.toUpperCase().split(/[\s,;]+/).filter(Boolean))].filter((g) => !genesApi.value.includes(g)),
)
const hallazgos = computed(() =>
  form.patologia_ids.map((id) => sugeridos.value[id]).find(Boolean)?.hallazgos_secundarios ?? [],
)

/** Estimación del Presupuesto (E16): USD 500 hasta 5 genes + USD 30 por gen adicional; los hallazgos no suman. */
const estimado = computed(() => {
  const n = genesApi.value.length + genesManuales.value.length
  return n ? 500 + 30 * Math.max(0, n - 5) : 0
})

async function enviar(): Promise<void> {
  const estudio = await ejecutar(() =>
    ok(
      api.POST('/medico/estudios', {
        body: {
          paciente_id: form.paciente_id!,
          patologia_ids: form.patologia_ids,
          genes_manuales: genesManuales.value,
          evalua_hallazgos_secundarios: form.evalua_hallazgos_secundarios,
        },
      }),
    ),
  )
  if (estudio) await router.push(`/medico/estudios/${estudio.id}?alta=1`)
}
</script>

<template>
  <section class="pagina">
    <div class="encabezado">
      <div>
        <h1>Alta Estudio</h1>
        <p>E4. Exoma clínico: genes de la API por cada Patología, más los que agregues a mano.</p>
      </div>
    </div>
    <form class="pagina" @submit.prevent="enviar">
      <div class="tarjeta formulario">
        <label class="campo">
          <span>Paciente</span>
          <select v-model="form.paciente_id" required>
            <option :value="null" disabled>Elegí un Paciente</option>
            <option v-for="p in pacientes ?? []" :key="p.id" :value="p.id">{{ p.nombre_completo }} · DNI {{ p.dni }}</option>
          </select>
          <small>¿No está? <RouterLink to="/medico/pacientes/nuevo">Dalo de alta</RouterLink>.</small>
        </label>
        <fieldset class="campo">
          <legend>Patologías sospechadas</legend>
          <label v-for="p in patologias ?? []" :key="p.id" class="fila">
            <input v-model="form.patologia_ids" type="checkbox" :value="p.id" /> {{ p.nombre }}
            <span v-if="sugeridos[p.id]?.vinculada_apigen === false" class="suave">
              · Sin vínculo con Apigen. Cargá sus genes manualmente.
            </span>
            <span v-else-if="sugeridos[p.id]" class="suave">· {{ sugeridos[p.id]!.genes.join(', ') }}</span>
          </label>
        </fieldset>
        <div v-if="erroresSeleccionados.length" class="fila">
          <Alerta v-for="id in erroresSeleccionados" :key="id" tipo="error">
            {{ patologias?.find((p) => p.id === id)?.nombre }} · {{ erroresGenes[id] }}
          </Alerta>
          <button class="boton" type="button" @click="cargarGenes(form.patologia_ids)">Reintentar consulta</button>
        </div>
        <label class="campo">
          <span>Genes manuales</span>
          <input v-model="manuales" placeholder="Símbolos HGNC separados por coma, p. ej. TP53, MYH7" />
        </label>
        <label class="fila">
          <input v-model="form.evalua_hallazgos_secundarios" type="checkbox" />
          Evaluar hallazgos secundarios<span v-if="hallazgos.length" class="suave"> ({{ hallazgos.join(', ') }}; no suman al Presupuesto)</span>
        </label>
      </div>
      <div class="tarjeta">
        <h2>Resumen</h2>
        <dl>
          <div class="dato"><dt>Genes de la API</dt><dd>{{ genesApi.join(', ') || '—' }}</dd></div>
          <div class="dato"><dt>Genes manuales</dt><dd>{{ genesManuales.join(', ') || '—' }}</dd></div>
          <div class="dato"><dt>Presupuesto estimado</dt><dd class="monto">{{ estimado ? usd(`${estimado}.00`) : '—' }}</dd></div>
        </dl>
        <p class="suave">El Administrativo emite el Presupuesto definitivo con la cobertura de la Obra Social.</p>
      </div>
      <Alerta v-if="error" tipo="error">{{ error }}</Alerta>
      <div class="fila">
        <button class="boton boton--primario" type="submit" :disabled="enCurso || !form.paciente_id || !form.patologia_ids.length">Dar de alta el Estudio</button>
        <RouterLink to="/medico" class="boton">Cancelar</RouterLink>
      </div>
    </form>
  </section>
</template>
