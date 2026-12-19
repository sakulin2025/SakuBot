<script setup lang="ts">
const props=defineProps<{schema:any,modelValue:Record<string,any>}>()
const emit=defineEmits<{'update:modelValue':[value:Record<string,any>]}>()
const labels:Record<string,string>={categories:'分类',holiday_policy:'假日口径',url:'订阅地址',content:'ICS 内容'}
const values:Record<string,string>={holiday:'放假',statutory:'法定假日',adjusted_rest:'调休休息',makeup_work:'补班',weekend:'周末',peak:'高峰',off_peak:'空闲',arrangement:'放假区间'}
function update(key:string,value:any){emit('update:modelValue',{...props.modelValue,[key]:value})}
function check(key:string,value:any,enabled:boolean){const list=props.modelValue[key]||[];update(key,enabled?[...new Set([...list,value])]:list.filter((item:any)=>item!==value))}
</script>
<template>
<div class="provider-fields">
 <SFormItem v-for="(field,key) in schema?.properties||{}" :key="key" :label="labels[String(key)]||String(key)">
 <div v-if="field.type==='array'&&field.items?.enum" class="choices"><SCheckbox v-for="value in field.items.enum" :key="value" :model-value="(modelValue[key]||[]).includes(value)" @update:model-value="check(String(key),value,$event)">{{values[value]||value}}</SCheckbox></div>
 <SSelect v-else-if="field.enum" :model-value="modelValue[key]" @update:model-value="update(String(key),$event)"><option v-for="value in field.enum" :key="value" :value="value">{{values[value]||value}}</option></SSelect>
 <SSwitch v-else-if="field.type==='boolean'" :model-value="!!modelValue[key]" @update:model-value="update(String(key),$event)"/>
 <STextarea v-else-if="key==='content'" :model-value="modelValue[key]||''" :rows="8" @update:model-value="update(String(key),$event)"/>
 <SInput v-else :model-value="modelValue[key]??''" :type="field.type==='number'||field.type==='integer'?'number':'text'" @update:model-value="update(String(key),field.type==='number'||field.type==='integer'?Number($event):$event)"/>
 </SFormItem>
</div>
</template>
<style scoped>.provider-fields{display:grid;gap:14px}.choices{display:flex;gap:12px;flex-wrap:wrap}</style>
