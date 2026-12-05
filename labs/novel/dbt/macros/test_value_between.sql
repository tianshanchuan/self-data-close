{# 通用断言：列值必须在 [min_value, max_value] 内（空值不算违规）。在 sources.yml 里这样用：
   - value_between: {min_value: 0, max_value: 1}
   dbt 约定：断言 SQL 返回的每一行都是一条违规，0 行才算通过。 #}
{% test value_between(model, column_name, min_value=None, max_value=None) %}
select {{ column_name }} as bad_value
from {{ model }}
where {{ column_name }} is not null
  and ({% if min_value is not none %}{{ column_name }} < {{ min_value }}{% else %}false{% endif %}
    or {% if max_value is not none %}{{ column_name }} > {{ max_value }}{% else %}false{% endif %})
{% endtest %}
