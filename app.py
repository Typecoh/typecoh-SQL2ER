from flask import Flask, render_template, request, jsonify, send_file
import graphviz
import math

from sql_parse_utils import (
    extract_create_tables,
    infer_many_many_entity_pairs,
    iter_data_columns,
    iter_foreign_key_child_parent,
)
import os
import tempfile
from datetime import datetime
import io

app = Flask(__name__)

class ERDiagramGenerator:
    def __init__(self):
        self.dot = graphviz.Graph('ER', 
                                 engine='neato',  
                                 graph_attr={
                                     'splines': 'line',
                                     'overlap': 'scale',
                                     'sep': '+30',
                                     'esep': '+20',
                                     'nodesep': '1.0',
                                     'charset': 'utf8'
                                 })
        self.dot.attr('node', shape='rectangle', fontname='Microsoft YaHei')
        self.dot.attr('edge', fontname='Microsoft YaHei', color='black', fontcolor='black')

    @staticmethod
    def _short_field_type(text: str, max_len: int = 56) -> str:
        t = ' '.join(text.replace('\n', ' ').split())
        if len(t) <= max_len:
            return t
        return t[: max_len - 1] + '\u2026'

    def parse_sql(self, sql_content, table_radius=6, field_radius=2, show_type=False):
        tables = extract_create_tables(sql_content)
        table_count = len(tables)

        tr, fr = float(table_radius), float(field_radius)
        total_fields = sum(len(list(iter_data_columns(b))) for _, b in tables)
        n_fk = sum(1 for _ in iter_foreign_key_child_parent(sql_content))
        n_mn = len(infer_many_many_entity_pairs(sql_content))
        approx_nodes = table_count + total_fields + n_fk + n_mn
        # Windows Graphviz neato + spline routing: "label: area too large for rtree" on large graphs
        dense = approx_nodes > 30 or table_count >= 5 or total_fields > 32
        if dense:
            boost = 1.2 + min(1.2, (approx_nodes - 30) / 90)
            tr *= boost
            fr *= min(2.0, 1.0 + boost * 0.35)
            self.dot.graph_attr['splines'] = 'false'
            self.dot.graph_attr['overlap'] = 'false'
        else:
            self.dot.graph_attr['splines'] = 'line'
            self.dot.graph_attr['overlap'] = 'scale'

        attr_font = '8' if dense and total_fields > 45 else '10'
        
        table_angle_step = 360 / table_count if table_count > 1 else 0
        
        table_positions = {}
        
        for i, (table_name, fields_text) in enumerate(tables):
            
            table_angle = i * table_angle_step
            table_x = tr * math.cos(math.radians(table_angle))
            table_y = tr * math.sin(math.radians(table_angle))
            
            table_positions[table_name] = (table_x, table_y)
            
            self.dot.node(table_name, table_name, 
                         pos=f"{table_x},{table_y}!",
                         fontname='Microsoft YaHei')
            
            field_matches = list(iter_data_columns(fields_text))
            field_count = len(field_matches)
            angle_step = 360 / field_count if field_count > 0 else 0
            
            for j, field in enumerate(field_matches):
                field_name, field_type = field[0], field[1]
                
                field_angle = j * angle_step
                field_x = table_x + fr * math.cos(math.radians(field_angle))
                field_y = table_y + fr * math.sin(math.radians(field_angle))
                
                field_node_name = f"{table_name}_{field_name}"
                if show_type:
                    field_label = f"{field_name}\n{self._short_field_type(field_type)}"
                else:
                    field_label = field_name
                
                self.dot.node(field_node_name, 
                            field_label,
                            shape='ellipse',
                            pos=f"{field_x},{field_y}!",
                            fontname='Microsoft YaHei',
                            fontsize=attr_font,
                            margin='0.06')
                
                self.dot.edge(table_name, field_node_name, color='black', fontcolor='black')
        
        self._draw_foreign_keys(sql_content, table_positions)

    @staticmethod
    def _diamond_pos(p1, p2, spread=0.0):
        x1, y1 = p1
        x2, y2 = p2
        dx, dy = x2 - x1, y2 - y1
        ln = math.hypot(dx, dy) or 1.0
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        ox, oy = -dy / ln, dx / ln
        return mx + ox * spread, my + oy * spread

    def _draw_foreign_keys(self, sql_content, table_positions):
        edge_kw = dict(color='black', fontcolor='black')
        rel_seq = 0

        for child, parent in iter_foreign_key_child_parent(sql_content):
            if parent not in table_positions or child not in table_positions:
                continue
            rel_seq += 1
            diamond_id = f'_rel_{rel_seq}'
            spread = 0.6 * (rel_seq % 5)
            if parent == child:
                tx, ty = table_positions[parent]
                mx, my = tx + 2.2, ty
            else:
                mx, my = self._diamond_pos(
                    table_positions[parent], table_positions[child], spread=spread
                )
            self.dot.node(
                diamond_id,
                '关联',
                shape='diamond',
                style='filled',
                fillcolor='white',
                color='black',
                pos=f'{mx},{my}!',
                width='0.55',
                height='0.38',
                fontsize='11',
                fontname='Microsoft YaHei',
            )
            self.dot.edge(parent, diamond_id, label='1', fontsize='10', **edge_kw)
            self.dot.edge(diamond_id, child, label='N', fontsize='10', **edge_kw)

        seen_mn: set[tuple[str, str]] = set()
        for p1, p2 in infer_many_many_entity_pairs(sql_content):
            if p1 not in table_positions or p2 not in table_positions:
                continue
            key = (p1, p2)
            if key in seen_mn:
                continue
            seen_mn.add(key)
            rel_seq += 1
            diamond_id = f'_rel_{rel_seq}'
            mx, my = self._diamond_pos(
                table_positions[p1], table_positions[p2], spread=1.2
            )
            self.dot.node(
                diamond_id,
                '关联',
                shape='diamond',
                style='filled',
                fillcolor='white',
                color='black',
                pos=f'{mx},{my}!',
                width='0.55',
                height='0.38',
                fontsize='11',
                fontname='Microsoft YaHei',
            )
            self.dot.edge(p1, diamond_id, label='M', fontsize='10', **edge_kw)
            self.dot.edge(diamond_id, p2, label='N', fontsize='10', **edge_kw)

    def generate(self, output_file):
        output_dir = os.path.dirname(output_file)
        if output_dir and not os.path.exists(output_dir):
            os.makedirs(output_dir)

        def _render():
            result = self.dot.render(output_file, format='png', cleanup=True)
            if not os.path.exists(result):
                raise Exception("图片生成失败")
            return result

        try:
            return _render()
        except Exception as e:
            err = str(e).lower()
            if 'rtree' in err or 'area too large' in err:
                self.dot.graph_attr['splines'] = 'false'
                self.dot.graph_attr['overlap'] = 'false'
                try:
                    return _render()
                except Exception as e2:
                    raise Exception(f"Graphviz错误: {str(e2)}")
            raise Exception(f"Graphviz错误: {str(e)}")

class DrawioGenerator:
    def __init__(self):
        self.next_id = 2  # 从2开始，因为0和1已被根节点使用

    def get_next_id(self):
        current_id = f"node_{self.next_id}"
        self.next_id += 1
        return current_id

    def generate_drawio(self, sql_content, table_radius=6, field_radius=2, show_type=False):
        xml = '''<?xml version="1.0" encoding="UTF-8"?>
<mxfile host="app.diagrams.net" modified="2024-01-01T00:00:00.000Z" agent="SQL ER Generator" version="21.1.1">
  <diagram id="ER-Diagram" name="ER图">
    <mxGraphModel dx="1000" dy="1000" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="1169" pageHeight="827" background="#ffffff" math="0" shadow="0">
      <root>
        <mxCell id="0"/>
        <mxCell id="1" parent="0"/>
'''
        
        tables = extract_create_tables(sql_content)
        table_count = len(tables)
        center_x, center_y = 400, 300
        
        table_ids = {}
        table_xy = {}
        
        for i, (table_name, fields_text) in enumerate(tables):
            
            angle = (2 * math.pi * i) / table_count if table_count > 1 else 0
            table_x = center_x + table_radius * 50 * math.cos(angle)
            table_y = center_y + table_radius * 50 * math.sin(angle)
            table_xy[table_name] = (table_x, table_y)
            
            table_id = self.get_next_id()
            table_ids[table_name] = table_id
            
            xml += f'''        <mxCell id="{table_id}" value="{table_name}" style="whiteSpace=wrap;html=1;strokeColor=#000000;fontColor=#000000;fillColor=#ffffff;" vertex="1" parent="1">
          <mxGeometry x="{table_x}" y="{table_y}" width="120" height="40" as="geometry"/>
        </mxCell>
'''
            
            fields = list(iter_data_columns(fields_text))
            field_count = len(fields)
            
            for j, field in enumerate(fields):
                field_name, field_type = field[0], field[1]
                
                field_angle = (2 * math.pi * j) / field_count if field_count > 0 else 0
                field_x = table_x + field_radius * 100 * math.cos(field_angle)
                field_y = table_y + field_radius * 100 * math.sin(field_angle)
                
                field_value = f"{field_name}&#10;{field_type}" if show_type else field_name
                
                field_id = self.get_next_id()
                xml += f'''        <mxCell id="{field_id}" value="{field_value}" style="ellipse;whiteSpace=wrap;html=1;strokeColor=#000000;fontColor=#000000;fillColor=#ffffff;" vertex="1" parent="1">
          <mxGeometry x="{field_x}" y="{field_y}" width="120" height="60" as="geometry"/>
        </mxCell>
'''
                
                line_id = self.get_next_id()
                xml += f'''        <mxCell id="{line_id}" style="endArrow=none;html=1;edgeStyle=none;strokeColor=#000000;fontColor=#000000;labelBackgroundColor=#ffffff;" edge="1" parent="1" source="{table_id}" target="{field_id}">
          <mxGeometry relative="1" as="geometry"/>
        </mxCell>
'''
        
        line_style = (
            'endArrow=none;html=1;edgeStyle=orthogonalEdgeStyle;'
            'strokeColor=#000000;fontColor=#000000;labelBackgroundColor=#ffffff;'
        )
        rel_i = 0

        def drawio_diamond_xy(x1, y1, x2, y2, spread=0.0):
            dx, dy = x2 - x1, y2 - y1
            ln = math.hypot(dx, dy) or 1.0
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            ox, oy = -dy / ln, dx / ln
            return mx + ox * spread, my + oy * spread

        for child, parent in iter_foreign_key_child_parent(sql_content):
            if parent not in table_ids or child not in table_ids:
                continue
            rel_i += 1
            x1, y1 = table_xy[parent]
            x2, y2 = table_xy[child]
            if parent == child:
                dmx, dmy = x1 + 140, y1
            else:
                dmx, dmy = drawio_diamond_xy(x1, y1, x2, y2, spread=12 * (rel_i % 5))
            dia_id = self.get_next_id()
            xml += f'''        <mxCell id="{dia_id}" value="关联" style="rhombus;whiteSpace=wrap;html=1;strokeColor=#000000;fontColor=#000000;fillColor=#ffffff;" vertex="1" parent="1">
          <mxGeometry x="{dmx - 36}" y="{dmy - 28}" width="72" height="56" as="geometry"/>
        </mxCell>
'''
            e1 = self.get_next_id()
            xml += f'''        <mxCell id="{e1}" value="1" style="{line_style}" edge="1" parent="1" source="{table_ids[parent]}" target="{dia_id}">
          <mxGeometry relative="1" as="geometry"/>
        </mxCell>
'''
            e2 = self.get_next_id()
            xml += f'''        <mxCell id="{e2}" value="N" style="{line_style}" edge="1" parent="1" source="{dia_id}" target="{table_ids[child]}">
          <mxGeometry relative="1" as="geometry"/>
        </mxCell>
'''

        seen_mn: set[tuple[str, str]] = set()
        for p1, p2 in infer_many_many_entity_pairs(sql_content):
            if p1 not in table_ids or p2 not in table_ids:
                continue
            key = (p1, p2)
            if key in seen_mn:
                continue
            seen_mn.add(key)
            rel_i += 1
            x1, y1 = table_xy[p1]
            x2, y2 = table_xy[p2]
            dmx, dmy = drawio_diamond_xy(x1, y1, x2, y2, spread=24)
            dia_id = self.get_next_id()
            xml += f'''        <mxCell id="{dia_id}" value="关联" style="rhombus;whiteSpace=wrap;html=1;strokeColor=#000000;fontColor=#000000;fillColor=#ffffff;" vertex="1" parent="1">
          <mxGeometry x="{dmx - 36}" y="{dmy - 28}" width="72" height="56" as="geometry"/>
        </mxCell>
'''
            e1 = self.get_next_id()
            xml += f'''        <mxCell id="{e1}" value="M" style="{line_style}" edge="1" parent="1" source="{table_ids[p1]}" target="{dia_id}">
          <mxGeometry relative="1" as="geometry"/>
        </mxCell>
'''
            e2 = self.get_next_id()
            xml += f'''        <mxCell id="{e2}" value="N" style="{line_style}" edge="1" parent="1" source="{dia_id}" target="{table_ids[p2]}">
          <mxGeometry relative="1" as="geometry"/>
        </mxCell>
'''
        
        xml += '''      </root>
    </mxGraphModel>
  </diagram>
</mxfile>'''
        
        return xml

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/generate', methods=['POST'])
def generate():
    sql_content = request.form.get('sql', '')
    show_type = request.form.get('show_type') == 'true'
    table_radius = float(request.form.get('table_radius', 6))
    field_radius = float(request.form.get('field_radius', 2))
    
    if not sql_content:
        return jsonify({'error': '请输入SQL语句'}), 400

    try:
        generator = ERDiagramGenerator()
        generator.parse_sql(sql_content, table_radius, field_radius, show_type)
        
        # 创建临时目录
        temp_dir = tempfile.mkdtemp()
        try:
            # 使用完整的绝对路径
            output_base = os.path.join(os.path.abspath(temp_dir), 'er_diagram')
            
            # 生成图片，graphviz会自动添加.png后缀
            output_path = generator.generate(output_base)
            
            # 确保文件存在
            if not os.path.exists(output_path):
                raise Exception("生成的图片文件未找到")
            
            # 读取图片并返回
            with open(output_path, 'rb') as f:
                image_data = f.read()
            
            # 清理临时文件
            try:
                os.unlink(output_path)  # 删除.png文件
                dot_file = f"{output_base}.dot"  # graphviz生成的dot文件
                if os.path.exists(dot_file):
                    os.unlink(dot_file)
            finally:
                os.rmdir(temp_dir)
            
            return send_file(
                io.BytesIO(image_data),
                mimetype='image/png',
                as_attachment=False
            )
            
        except Exception as e:
            # 清理临时目录
            if os.path.exists(temp_dir):
                for file in os.listdir(temp_dir):
                    os.unlink(os.path.join(temp_dir, file))
                os.rmdir(temp_dir)
            raise Exception(f"生成图片失败: {str(e)}")
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/export-drawio', methods=['POST'])
def export_drawio():
    sql_content = request.form.get('sql', '')
    show_type = request.form.get('show_type') == 'true'
    table_radius = float(request.form.get('table_radius', 6))
    field_radius = float(request.form.get('field_radius', 2))
    
    if not sql_content:
        return jsonify({'error': '请输入SQL语句'}), 400

    try:
        generator = DrawioGenerator()
        xml_content = generator.generate_drawio(sql_content, table_radius, field_radius, show_type)
        
        # 检查是否需要下载文件
        if request.args.get('download') == 'true':
            return send_file(
                io.BytesIO(xml_content.encode('utf-8')),
                mimetype='application/xml',
                as_attachment=True,
                download_name='er_diagram.drawio'
            )
        else:
            # 直接返回 XML 内容
            return xml_content, 200, {'Content-Type': 'application/xml'}
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True) 