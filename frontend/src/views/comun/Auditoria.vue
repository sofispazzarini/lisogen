<script setup lang="ts">
import { computed, reactive, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, ok, type Esquemas } from '@/api/cliente'
import Estado from '@/components/Estado.vue'
import { useAuthStore } from '@/stores/auth'
import { usarCarga } from '@/utils/composables'
import { fechaHora } from '@/utils/formato'

/** Auditoría (DECISIONES D5): cambios de Estudios, Muestras, Lotes y Pacientes con quién y cuándo.
 * La usan todos los roles; el backend devuelve sólo lo que cada uno puede ver. */
type Entidad = Esquemas['EventoAuditoria']['entidad']
type Evento = Esquemas['EventoAuditoria']

const auth = useAuthStore()
const route = useRoute()
const rol = computed(() => auth.rol)
const veTodo = computed(() => rol.value === 'GERENTE_MEDICO' || rol.value === 'ADMINISTRATIVO')

const ENTIDADES: { valor: Entidad; texto: string }[] = [
  { valor: 'ESTUDIO', texto: 'Estudios' },
  { valor: 'MUESTRA', texto: 'Muestras' },
  { valor: 'LOTE', texto: 'Lotes' },
  { valor: 'PACIENTE', texto: 'Pacientes' },
]
const entidadesVisibles = computed(() =>
  ENTIDADES.filter((e) => e.valor !== 'LOTE' || !['MEDICO_TRATANTE', 'PACIENTE'].includes(rol.value ?? '')).map((e) =>
    rol.value === 'PACIENTE' && e.valor === 'PACIENTE' ? { ...e, texto: 'Mis datos' } : e,
  ),
)
const tituloVista = computed(() => (rol.value === 'PACIENTE' ? 'Historial de cambios' : 'Auditoría'))

function numero(valor: unknown): number | undefined {
  const n = Number(valor)
  return Number.isInteger(n) && n > 0 ? n : undefined
}

const filtros = reactive({
  entidades: [] as Entidad[],
  desde: '',
  hasta: '',
  consultas: false,
  estudio_id: numero(route.query.estudio_id),
  paciente_id: numero(route.query.paciente_id),
})

const { datos: eventos, cargando, error, recargar } = usarCarga(() =>
  ok(
    api.GET('/auditoria', {
      params: {
        query: {
          entidad: filtros.entidades.length ? filtros.entidades : undefined,
          desde: filtros.desde || undefined,
          hasta: filtros.hasta || undefined,
          incluir_consultas: veTodo.value && filtros.consultas,
          estudio_id: filtros.estudio_id,
          paciente_id: filtros.paciente_id,
          limite: 300,
        },
      },
    }),
  ),
)
watch(
  () => [filtros.entidades.slice(), filtros.desde, filtros.hasta, filtros.consultas, filtros.estudio_id, filtros.paciente_id],
  () => void recargar(),
)

function quitarFiltroDeOrigen(): void {
  filtros.estudio_id = undefined
  filtros.paciente_id = undefined
}

const ETIQUETA_ENTIDAD: Record<Entidad, string> = { ESTUDIO: 'Estudio', MUESTRA: 'Muestra', LOTE: 'Lote', PACIENTE: 'Paciente' }

/** Enlace al detalle según el rol (sólo donde el rol tiene esa pantalla). */
function enlace(e: Evento): string | null {
  if (e.entidad === 'PACIENTE') return rol.value === 'MEDICO_TRATANTE' && e.paciente_id ? `/medico/pacientes/${e.paciente_id}` : null
  if (!e.estudio_id) return null
  if (rol.value === 'MEDICO_TRATANTE') return `/medico/estudios/${e.estudio_id}`
  if (rol.value === 'PACIENTE') return `/paciente/estudios/${e.estudio_id}`
  if (rol.value === 'ADMINISTRATIVO') return `/administrativo/estudios/${e.estudio_id}`
  return null
}

const descripcionAlcance = computed(() => {
  switch (rol.value) {
    case 'GERENTE_MEDICO':
    case 'ADMINISTRATIVO':
      return 'Todos los cambios del sistema.'
    case 'MEDICO_TRATANTE':
      return 'Los cambios de tus Estudios, sus Muestras y tus Pacientes.'
    case 'PACIENTE':
      return 'Los cambios de tus Estudios, tus Muestras y tus datos.'
    default:
      return 'Los cambios que hiciste vos.'
  }
})
</script>

<template>
  <section class="pagina">
    <div class="encabezado">
      <div>
        <h1>{{ tituloVista }}</h1>
        <p>Qué cambió, quién lo hizo y cuándo. {{ descripcionAlcance }}</p>
      </div>
    </div>

    <form class="tarjeta filtros" @submit.prevent>
      <fieldset class="campo">
        <legend>Mostrar</legend>
        <div class="fila">
          <label v-for="e in entidadesVisibles" :key="e.valor" class="fila"><input v-model="filtros.entidades" type="checkbox" :value="e.valor" /> {{ e.texto }}</label>
        </div>
      </fieldset>
      <label class="campo"><span>Desde</span><input v-model="filtros.desde" type="date" :max="filtros.hasta || undefined" /></label>
      <label class="campo"><span>Hasta</span><input v-model="filtros.hasta" type="date" :min="filtros.desde || undefined" /></label>
      <label v-if="veTodo" class="fila consultas"><input v-model="filtros.consultas" type="checkbox" /> Incluir consultas (quién vio fichas, Estudios y Resultados)</label>
    </form>
    <p v-if="filtros.estudio_id || filtros.paciente_id" class="suave">
      Filtrado por {{ filtros.estudio_id ? 'un Estudio' : 'un Paciente' }} ·
      <button class="enlace" type="button" @click="quitarFiltroDeOrigen">Ver todo</button>
    </p>

    <Estado :cargando="cargando && !eventos" :error="error">
      <div v-if="eventos" class="tarjeta tabla-contenedor">
        <table v-if="eventos.length" class="tabla tabla--apilable">
          <thead>
            <tr><th>Fecha y hora</th><th>Qué</th><th>Cambio</th><th>Quién</th></tr>
          </thead>
          <tbody>
            <tr v-for="e in eventos" :key="e.clave" :class="{ consulta: e.es_consulta }">
              <td>{{ fechaHora(e.fecha) }}</td>
              <td data-etiqueta="Qué">
                <small class="suave">{{ ETIQUETA_ENTIDAD[e.entidad] }}</small><br />
                <RouterLink v-if="enlace(e)" :to="enlace(e)!">{{ e.referencia }}</RouterLink>
                <template v-else>{{ e.referencia }}</template>
              </td>
              <td data-etiqueta="Cambio">
                {{ e.descripcion }}
                <small v-if="e.motivo" class="suave motivo">{{ e.motivo }}</small>
                <ul v-if="e.cambios.length" class="cambios">
                  <li v-for="c in e.cambios" :key="c.campo">
                    <span class="suave">{{ c.etiqueta }}:</span>&nbsp;<del>{{ c.antes ?? '(vacío)' }}</del> → <ins>{{ c.despues ?? '(vacío)' }}</ins>
                  </li>
                </ul>
              </td>
              <td data-etiqueta="Quién">{{ e.usuario }}</td>
            </tr>
          </tbody>
        </table>
        <p v-else class="vacio">No hay cambios para estos filtros.</p>
        <p v-if="eventos.length >= 300" class="suave">Se muestran los 300 más recientes. Acotá las fechas para ver otros.</p>
      </div>
    </Estado>
  </section>
</template>

<style scoped>
.filtros { display: flex; flex-wrap: wrap; gap: 12px 20px; align-items: flex-end; }
.filtros fieldset { border: 0; margin: 0; padding: 0; }
.consultas { align-self: center; }
.motivo { display: block; white-space: pre-line; }
.cambios { margin: 4px 0 0; padding: 0; list-style: none; font-size: 14px; }
.cambios del { color: var(--tono-error-texto); }
.cambios ins { color: var(--tono-exito-texto); text-decoration: none; }
tr.consulta td { color: var(--color-texto-suave, inherit); font-style: italic; }
.enlace { background: none; border: 0; padding: 0; font: inherit; color: var(--color-primario); text-decoration: underline; cursor: pointer; }
</style>
