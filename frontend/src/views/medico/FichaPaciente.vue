<script setup lang="ts">
import { computed, onScopeDispose, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ok, type Esquemas } from '@/api/cliente'
import Alerta from '@/components/Alerta.vue'
import Estado from '@/components/Estado.vue'
import FormFamiliares from '@/components/FormFamiliares.vue'
import PanelCdss from '@/components/PanelCdss.vue'
import TablaEstudios from '@/components/TablaEstudios.vue'
import { mensajeDeError, usarAccion, usarCarga } from '@/utils/composables'
import { errorFamiliares } from '@/utils/familiares'
import { etiquetaParentesco, fecha, fechaHora, titulo } from '@/utils/formato'

const props = defineProps<{ id: string }>()
const route = useRoute()
const router = useRouter()
const pid = computed(() => Number(props.id))

const { datos: ficha, cargando, error, recargar } = usarCarga(() =>
  ok(api.GET('/medico/pacientes/{paciente_id}', { params: { path: { paciente_id: pid.value } } })),
)
const { datos: patologias } = usarCarga(() => ok(api.GET('/medico/patologias')))

// CDSS (Módulo 4): consulta automática en segundo plano con los síntomas del Paciente
const cdssResultado = ref<Esquemas['CdssDiagnosticoSalida'] | null>(null)
const cdssCargando = ref(false)
const cdssError = ref<string | null>(null)
let cdssSolicitudId = 0

async function consultarCdssPaciente(): Promise<void> {
  const actual = ficha.value
  if (!actual || !actual.sintomas.length) {
    cdssSolicitudId++
    cdssResultado.value = null
    cdssError.value = null
    cdssCargando.value = false
    return
  }
  const miId = ++cdssSolicitudId
  cdssCargando.value = true
  cdssError.value = null
  try {
    const r = await ok(api.POST('/medico/pacientes/{paciente_id}/cdss', { params: { path: { paciente_id: actual.id } } }))
    if (miId !== cdssSolicitudId) return
    cdssResultado.value = r
  } catch (e) {
    if (miId !== cdssSolicitudId) return
    cdssResultado.value = null
    cdssError.value = mensajeDeError(e)
  } finally {
    if (miId === cdssSolicitudId) cdssCargando.value = false
  }
}

watch(
  () => ficha.value?.id,
  () => {
    void consultarCdssPaciente()
  },
)
onScopeDispose(() => {
  cdssSolicitudId++
})

// E3: agregar familiares y regenerar el Familiograma
const familiares = ref<Esquemas['FamiliarEntrada'][]>([])
const familiograma = usarAccion()
const errorFilas = ref<string | null>(null)
async function cargarFamiliograma(): Promise<void> {
  errorFilas.value = errorFamiliares(familiares.value)
  if (errorFilas.value) return
  const r = await familiograma.ejecutar(
    () =>
      ok(
        api.POST('/medico/pacientes/{paciente_id}/familiograma', {
          params: { path: { paciente_id: pid.value } },
          body: { familiares: familiares.value },
        }),
      ),
    'Familiograma actualizado.',
  )
  if (r) {
    familiares.value = []
    await recargar()
  }
}

// Quitar un familiar cargado por error (SUPUESTO S47): regenera el Familiograma sin él
const quitando = usarAccion()
async function quitarFamiliar(id: number, nombre: string): Promise<void> {
  if (!window.confirm(`¿Quitar a ${nombre} de los familiares? Queda registrado en el historial.`)) return
  const r = await quitando.ejecutar(
    () =>
      ok(
        api.DELETE('/medico/pacientes/{paciente_id}/familiares/{familiar_id}', {
          params: { path: { paciente_id: pid.value, familiar_id: id } },
        }),
      ),
    'Familiar quitado.',
  )
  if (r) await recargar()
}

// Historial de la familia (SUPUESTO S41): unir al Paciente a la familia de otro con su número
const familia = reactive({ codigo: '', editando: false })
const accionFamilia = usarAccion()
async function vincularFamilia(): Promise<void> {
  const r = await accionFamilia.ejecutar(
    () =>
      ok(
        api.PUT('/medico/pacientes/{paciente_id}/familia', {
          params: { path: { paciente_id: pid.value } },
          body: { familia_codigo: familia.codigo.trim() },
        }),
      ),
    'Paciente vinculado a la familia.',
  )
  if (r) {
    familia.codigo = ''
    familia.editando = false
    await recargar()
  }
}

// E6: Reanálisis de un Estudio Finalizado
const finalizados = computed(() => (ficha.value?.estudios ?? []).filter((e) => e.estado === 'FINALIZADO'))
const reanalisis = reactive({ estudio_id: null as number | null, patologia_ids: [] as number[], genes: '' })
const accionReanalisis = usarAccion()
async function solicitarReanalisis(): Promise<void> {
  if (!reanalisis.estudio_id) return
  const nuevo = await accionReanalisis.ejecutar(() =>
    ok(
      api.POST('/medico/estudios/{estudio_id}/reanalisis', {
        params: { path: { estudio_id: reanalisis.estudio_id! } },
        body: {
          patologia_ids: reanalisis.patologia_ids,
          genes_manuales: reanalisis.genes.split(/[\s,;]+/).filter(Boolean),
        },
      }),
    ),
  )
  if (nuevo) await router.push(`/medico/estudios/${nuevo.id}`)
}

// Acciones del historial de la ficha: el backend manda el código y el detalle
const ACCIONES_HISTORIAL: Record<string, string> = {
  FAMILIARES_AGREGADOS: 'Agregó familiares',
  FAMILIAR_ELIMINADO: 'Quitó un familiar',
  FAMILIOGRAMA_REGENERADO: 'Regeneró el Familiograma',
  FAMILIA_VINCULADA: 'Vinculó a otra familia',
}
const accionHistorial = (codigo: string): string => ACCIONES_HISTORIAL[codigo] ?? titulo(codigo)
</script>

<template>
  <section class="pagina">
    <Estado :cargando="cargando" :error="error">
      <template v-if="ficha">
        <div class="encabezado">
          <div>
            <h1>{{ ficha.nombre }} {{ ficha.apellido }}</h1>
            <p>DNI {{ ficha.dni }} · {{ ficha.obra_social ?? 'Particular' }}<template v-if="ficha.nro_afiliado"> · Afiliado {{ ficha.nro_afiliado }}</template></p>
          </div>
          <RouterLink :to="`/medico/estudios/nuevo?paciente=${ficha.id}`" class="boton boton--primario">Alta Estudio</RouterLink>
        </div>
        <Alerta v-if="route.query.alta" tipo="exito">Paciente dado de alta. Le enviamos por mail sus credenciales de acceso.</Alerta>

        <div class="grilla-2">
          <div class="tarjeta">
            <h2>Datos</h2>
            <dl>
              <div class="dato">
                <dt>Familia</dt>
                <dd>
                  <strong>{{ ficha.familia_codigo }}</strong> ·
                  <RouterLink :to="`/medico/familias/${ficha.familia_codigo}`">Ver historial de la familia</RouterLink> ·
                  <button class="enlace" type="button" @click="familia.editando = !familia.editando">Vincular a otra familia</button>
                </dd>
              </div>
              <form v-if="familia.editando" class="fila" @submit.prevent="vincularFamilia">
                <input v-model="familia.codigo" placeholder="FAM-000123" aria-label="Número de familia" pattern="\s*[Ff][Aa][Mm]-\d{6}\s*" required />
                <button class="boton boton--chico" type="submit" :disabled="accionFamilia.enCurso.value">Vincular</button>
              </form>
              <Alerta v-if="accionFamilia.error.value" tipo="error">{{ accionFamilia.error.value }}</Alerta>
              <Alerta v-if="accionFamilia.exito.value" tipo="exito">{{ accionFamilia.exito.value }}</Alerta>
              <div class="dato">
                <dt>Alta</dt>
                <dd>{{ fechaHora(ficha.fecha_alta) }} · {{ ficha.medico_alta.nombre }} (matrícula {{ ficha.medico_alta.matricula }})</dd>
              </div>
              <div class="dato"><dt>Nacimiento</dt><dd>{{ fecha(ficha.fecha_nacimiento) }}<template v-if="ficha.es_menor_al_alta"> (menor de edad al alta)</template></dd></div>
              <div class="dato"><dt>Teléfono</dt><dd>{{ ficha.telefono }}</dd></div>
              <div class="dato"><dt>Mail de contacto</dt><dd>{{ ficha.email_contacto }}</dd></div>
              <div class="dato">
                <dt>Diagnóstico presuntivo</dt>
                <dd>{{ ficha.diagnosticos.map((d) => `${d.patologia} (sospecha ${titulo(d.tipo_sospecha).toLowerCase()})`).join(', ') }}</dd>
              </div>
              <div class="dato"><dt>Síntomas</dt><dd>{{ ficha.sintomas.map((s) => s.termino).join(', ') }}</dd></div>
            </dl>
            <div v-if="ficha.sintomas.length" style="margin-top: 12px">
              <PanelCdss
                :resultado="cdssResultado"
                :cargando="cdssCargando"
                :error="cdssError"
                @reintentar="consultarCdssPaciente"
              />
            </div>
            <h2 style="margin-top: 16px">Historia clínica</h2>
            <p style="white-space: pre-line">{{ ficha.resumen_historia_clinica }}</p>
          </div>

          <div class="tarjeta formulario">
            <h2>Familiograma</h2>
            <template v-if="ficha.familiograma_url">
              <!-- SVG saneado en el backend; en <img> además no ejecuta scripts -->
              <img v-if="ficha.familiograma_mime === 'image/svg+xml'" :src="ficha.familiograma_url" alt="Familiograma del Paciente" class="familiograma" />
              <a :href="ficha.familiograma_url" class="boton boton--chico" rel="noopener">
                {{ ficha.familiograma_mime === 'image/svg+xml' ? 'Descargar Familiograma (SVG)' : 'Ver Familiograma (PDF)' }}
              </a>
            </template>
            <Alerta v-for="(a, i) in ficha.familiograma_advertencias" :key="`adv-${i}`" tipo="info">{{ a.mensaje }}</Alerta>
            <ul v-if="ficha.familiares.length" class="lista-plana">
              <li v-for="(f, i) in ficha.familiares" :key="i">
                <strong>{{ etiquetaParentesco(f.parentesco, f.lado) }}</strong>: {{ [f.nombre, f.apellido].filter(Boolean).join(' ') }}
                <span v-if="f.patologia_diagnosticada" class="suave"> · diagnóstico de {{ f.patologia_diagnosticada }}</span>
                <span v-if="f.sintomas" class="suave"> · {{ f.sintomas }}</span>
                <button class="boton boton--chico boton--peligro" type="button" :disabled="quitando.enCurso.value" @click="quitarFamiliar(f.id, f.nombre)">Quitar</button>
              </li>
            </ul>
            <p v-else class="suave">Sin familiares cargados.</p>
            <FormFamiliares v-model="familiares" :patologias="patologias ?? []" />
            <Alerta v-if="quitando.error.value" tipo="error">{{ quitando.error.value }}</Alerta>
            <Alerta v-if="quitando.exito.value" tipo="exito">{{ quitando.exito.value }}</Alerta>
            <Alerta v-if="errorFilas" tipo="error">{{ errorFilas }}</Alerta>
            <Alerta v-if="familiograma.error.value" tipo="error">{{ familiograma.error.value }}</Alerta>
            <Alerta v-if="familiograma.exito.value" tipo="exito">{{ familiograma.exito.value }}</Alerta>
            <button v-if="familiares.length" class="boton" type="button" :disabled="familiograma.enCurso.value" @click="cargarFamiliograma">
              Guardar familiares y generar Familiograma
            </button>
            <button v-else-if="ficha.familiares.length" class="boton boton--chico" type="button" :disabled="familiograma.enCurso.value" @click="cargarFamiliograma">
              Generar Familiograma de nuevo
            </button>
          </div>
        </div>

        <div class="tarjeta">
          <h2>Historial de cambios</h2>
          <p class="suave">Cambios en la ficha y en los familiares del Paciente: quién los hizo y cuándo.</p>
          <ul class="lista-plana">
            <li v-for="(c, i) in ficha.historial" :key="`cambio-${i}`">
              <strong>{{ fechaHora(c.fecha) }}</strong> · {{ c.autor }}: {{ accionHistorial(c.accion) }}
              <span v-if="c.detalle" class="suave"> · {{ c.detalle }}</span>
            </li>
            <li>
              <strong>{{ fechaHora(ficha.fecha_alta) }}</strong> · {{ ficha.medico_alta.nombre }}: Alta del Paciente
            </li>
          </ul>
        </div>

        <div class="tarjeta">
          <h2>Historial de Estudios</h2>
          <TablaEstudios :estudios="ficha.estudios" :mostrar-paciente="false" :enlace="(e) => `/medico/estudios/${e.id}`" vacio="El Paciente todavía no tiene Estudios." />
        </div>

        <form v-if="finalizados.length" class="tarjeta formulario" @submit.prevent="solicitarReanalisis">
          <h2>Solicitar Reanálisis <small class="suave">(E6)</small></h2>
          <p class="suave">Analiza otros genes del mismo exoma, sin nueva extracción: pasa directo a bioinformática.</p>
          <label class="campo">
            <span>Estudio Finalizado</span>
            <select v-model="reanalisis.estudio_id" required>
              <option :value="null" disabled>Elegí el Estudio</option>
              <option v-for="e in finalizados" :key="e.id" :value="e.id">{{ e.codigo }} · {{ e.patologias.join(', ') }}</option>
            </select>
          </label>
          <fieldset class="campo">
            <legend>Nueva sospecha (opcional): suma los genes de la API</legend>
            <label v-for="p in patologias ?? []" :key="p.id" class="fila"><input v-model="reanalisis.patologia_ids" type="checkbox" :value="p.id" /> {{ p.nombre }}</label>
          </fieldset>
          <label class="campo">
            <span>Genes a analizar</span>
            <input v-model="reanalisis.genes" placeholder="Símbolos HGNC separados por coma, p. ej. NPC1, NPC2" />
            <small>Los genes ya analizados en este exoma se descartan.</small>
          </label>
          <Alerta v-if="accionReanalisis.error.value" tipo="error">{{ accionReanalisis.error.value }}</Alerta>
          <button class="boton boton--primario" type="submit" :disabled="accionReanalisis.enCurso.value">Solicitar Reanálisis</button>
        </form>
      </template>
    </Estado>
  </section>
</template>

<style scoped>
.enlace { background: none; border: 0; padding: 0; font: inherit; color: var(--color-primario); text-decoration: underline; cursor: pointer; }
.familiograma { display: block; max-width: 100%; height: auto; background: #fff; border: 1px solid var(--color-borde); border-radius: var(--radio-chico); }
</style>
