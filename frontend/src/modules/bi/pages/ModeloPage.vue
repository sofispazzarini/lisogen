<script setup lang="ts">
/** "Cómo está hecho": el camino de un dato, de la base operativa al tablero, y la última carga del DW. */
import { computed } from 'vue'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { biApi } from '../api'
import { useBi } from '../composables/useBi'
import { decimal, entero, fechaCorte, fechaHora } from '../formato'

const { datos, cargando, mensajeError } = useBi(() => ({}), () => biApi.etl())

const hechos = computed(() => (datos.value?.tablas ?? []).filter((t) => t.tipo === 'hecho'))
const dimensiones = computed(() => (datos.value?.tablas ?? []).filter((t) => t.tipo === 'dimension'))
const validaciones = computed(() => datos.value?.validaciones ?? [])
const todasOk = computed(() => validaciones.value.length > 0 && validaciones.value.every((v) => v.ok))

const CAMINO = [
  { titulo: 'lisogen', detalle: 'base operativa (Postgres)', nota: 'la usa la app todos los días' },
  { titulo: 'ETL', detalle: 'python -m app.etl', nota: 'recrea el DW y corre 11 validaciones' },
  { titulo: 'lisogen_dw', detalle: 'modelo estrella', nota: 'hechos + dimensiones' },
  { titulo: '/api/bi', detalle: 'FastAPI, rol bi_reader', nota: 'sólo lectura: agrega con SQL' },
  { titulo: 'Tablero', detalle: 'Vue + shadcn-vue', nota: 'sólo muestra: no calcula métricas' },
] as const

/** Qué guarda cada tabla (el grano); texto fijo para la explicación, no sale del DW. */
const GRANO: Record<string, string> = {
  fact_estudio: 'una fila por Estudio, con su estado actual, días y montos',
  fact_paso_estado: 'una fila por paso del historial de estados de cada Estudio',
  fact_movimiento_financiero: 'una fila por movimiento de caja (pagos, coberturas, cupones)',
  dim_fecha: 'un día del calendario, con mes, trimestre y año',
  dim_estado: 'estado del Estudio, su etapa y quién es responsable',
  dim_paciente: 'Paciente seudonimizado (sin datos personales)',
  dim_medico: 'Médico Tratante y su especialidad',
  dim_patologia: 'patología y su grupo',
  dim_obra_social: 'Obra Social, nombre corto y tipo de cobertura',
  dim_centro_extraccion: 'Centro de Extracción, provincia y coordenadas',
  dim_perfil_estudio: 'tipo de Estudio y de sospecha',
  dim_tipo_movimiento: 'tipo de movimiento de caja y su naturaleza',
  dim_tramo_deuda: 'tramo de antigüedad de la deuda',
}
</script>

<template>
  <section class="grid gap-6" aria-labelledby="titulo-modelo">
    <div>
      <h1 id="titulo-modelo">¿De dónde salen estos números?</h1>
      <p class="text-muted-foreground">El camino de un dato desde la base operativa hasta el tablero.</p>
    </div>

    <ol class="m-0 grid list-none gap-4 p-0 md:grid-cols-[repeat(5,minmax(0,1fr))]" aria-label="Camino de un dato" data-diagrama>
      <li v-for="(paso, i) in CAMINO" :key="paso.titulo" class="relative">
        <div class="bg-card h-full rounded-lg border p-4" :class="i === 2 && 'border-primary/60 bg-primary/5'">
          <p class="font-mono text-sm font-semibold">{{ paso.titulo }}</p>
          <p class="text-sm">{{ paso.detalle }}</p>
          <p class="text-muted-foreground mt-1 text-xs">{{ paso.nota }}</p>
        </div>
        <span
          v-if="i < CAMINO.length - 1"
          class="bg-background text-primary absolute top-1/2 -right-[18px] z-10 hidden size-5 -translate-y-1/2 items-center justify-center rounded-full text-base font-bold md:flex"
          aria-hidden="true"
        >→</span>
      </li>
    </ol>

    <p v-if="mensajeError" class="text-muted-foreground" role="alert">{{ mensajeError }}</p>

    <div class="grid gap-4 lg:grid-cols-2">
      <Card class="gap-4" data-ultima-carga>
        <CardHeader class="gap-1">
          <CardTitle class="text-base">Última carga</CardTitle>
          <CardDescription>Cada corrida del ETL recrea el DW completo en una sola transacción.</CardDescription>
        </CardHeader>
        <CardContent>
          <Skeleton v-if="cargando" class="h-28 w-full" />
          <dl v-else-if="datos" class="grid grid-cols-[auto_1fr] gap-x-6 gap-y-3 text-sm">
            <dt class="text-muted-foreground">Corte</dt>
            <dd class="font-semibold">{{ fechaCorte(datos.corte) }}</dd>
            <dt class="text-muted-foreground">Ejecutado</dt>
            <dd class="font-semibold tabular-nums">{{ fechaHora(datos.ejecutado) }}</dd>
            <dt class="text-muted-foreground">Duración</dt>
            <dd class="font-semibold tabular-nums">
              {{ datos.duracion_s === null ? 'sin dato' : `${decimal(datos.duracion_s)} s` }}
            </dd>
            <dt class="text-muted-foreground">Filas cargadas</dt>
            <dd class="font-semibold tabular-nums">
              {{ entero(datos.tablas.reduce((t, x) => t + x.filas, 0)) }} en {{ datos.tablas.length }} tablas
            </dd>
          </dl>
        </CardContent>
      </Card>

      <Card class="gap-4" data-validaciones>
        <CardHeader class="gap-1">
          <CardTitle class="text-base">Validaciones</CardTitle>
          <CardDescription>
            {{ todasOk ? `Pasaron las ${validaciones.length}: si una falla, el ETL hace rollback y el DW queda como estaba.` : 'La corrida no guardó el resultado de las validaciones.' }}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Skeleton v-if="cargando" class="h-48 w-full" />
          <ol v-else class="m-0 grid list-none gap-1.5 p-0 text-sm">
            <li v-for="v in validaciones" :key="v.nro" class="flex items-start gap-2">
              <span
                class="mt-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded-full text-[10px] font-bold"
                :class="v.ok ? 'bg-primary text-primary-foreground' : 'bg-alerta text-white'"
                :aria-label="v.ok ? 'pasó' : 'falló'"
              >{{ v.ok ? '✓' : '✗' }}</span>
              <span><span class="text-muted-foreground tabular-nums">{{ v.nro }}.</span> {{ v.descripcion }}</span>
            </li>
          </ol>
        </CardContent>
      </Card>

      <Card class="gap-4 lg:col-span-2" data-tablas>
        <CardHeader class="gap-1">
          <CardTitle class="text-base">Tablas del DW</CardTitle>
          <CardDescription>Los hechos guardan lo que pasó; las dimensiones, por qué se puede filtrar y agrupar.</CardDescription>
        </CardHeader>
        <CardContent>
          <Skeleton v-if="cargando" class="h-64 w-full" />
          <Table v-else>
            <TableHeader>
              <TableRow>
                <TableHead>Tabla</TableHead>
                <TableHead>Qué guarda</TableHead>
                <TableHead class="text-right">Filas</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <template v-for="grupo in [{ nombre: 'Hechos', filas: hechos }, { nombre: 'Dimensiones', filas: dimensiones }]" :key="grupo.nombre">
                <TableRow class="hover:bg-transparent">
                  <TableCell colspan="3" class="text-muted-foreground pt-4 text-xs font-semibold tracking-wide uppercase">
                    {{ grupo.nombre }} ({{ grupo.filas.length }})
                  </TableCell>
                </TableRow>
                <TableRow v-for="t in grupo.filas" :key="t.tabla">
                  <TableCell class="font-mono text-xs">{{ t.tabla }}</TableCell>
                  <TableCell class="text-muted-foreground">{{ GRANO[t.tabla] ?? '' }}</TableCell>
                  <TableCell class="text-right tabular-nums">{{ entero(t.filas) }}</TableCell>
                </TableRow>
              </template>
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  </section>
</template>
