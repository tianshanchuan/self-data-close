{#- 版本作用域（#4）：dbt test --vars '{ds_node: dataset.coco, ds_version: 9}' 时只断言该版本；不传则断言全部版本 -#}
{% macro version_scope(alias='') -%}
  {%- set node = var('ds_node', '') -%}
  {%- set ver = var('ds_version', '') -%}
  {%- set p = (alias ~ '.') if alias else '' -%}
  {%- if node and ver != '' -%}
    {{ p }}dataset_node = '{{ node }}' and {{ p }}dataset_version = {{ ver }}
  {%- else -%}
    1 = 1
  {%- endif -%}
{%- endmacro %}
