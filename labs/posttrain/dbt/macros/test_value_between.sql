{% test value_between(model, column_name, min_value=none, max_value=none) %}
-- 通用列级断言：数值必须落在 [min_value, max_value] 内（不给的一边不检查）
select {{ column_name }} from {{ model }}
where {{ column_name }} is null
{% if min_value is not none %} or {{ column_name }} < {{ min_value }}{% endif %}
{% if max_value is not none %} or {{ column_name }} > {{ max_value }}{% endif %}
{% endtest %}
