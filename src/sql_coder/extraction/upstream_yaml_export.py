"""Original export body, unmodified. Bound to per-call data ports by dd_export."""
def convert_dd_to_yaml(customer_id, subject_id):

    yaml_data={}
    
    subjects=get_customer_subjects(customer_id)
    #print(subjects)
    
    if subject_id in subjects:
        subject=subjects[subject_id]
        
        if subject['table_group_name']:
            yaml_data['name']=subject['table_group_name']
        else:
            yaml_data['name']=subject['name']
            
        yaml_data['description']=subject['short_desc']
        yaml_data['ai_context']={'ai_name':subject['name']}
        
        #Add tables/columns
        yaml_data['tables']={}
        
        subject_tables=subject['table_group_table']
        tables=get_tables(customer_id)
        columns=get_columns(customer_id)
        
        for table_name in subject_tables:
            table_detail=tables[table_name]
            
            table_alias=table_detail['alias']
            if table_alias:
                table_synonyms=table_alias.split("|")
            else:
                 table_synonyms=[]
                 
            table_ai_context={'ai_name': table_detail['comment'], 'weight': table_detail['priority'], 'synonyms': table_synonyms, 'default_datetime_field': ''}
            table_note=table_detail.get('note')
            if table_note is not None and str(table_note).strip()!='':
                table_ai_context['note']=table_note

            table={'name': table_name}
            table_description=table_detail.get('description')
            if table_description is not None and str(table_description).strip()!='':
                table['description']=table_description
            table['ai_context']=table_ai_context
        
            #colums
            table['fields']=[]
            table_columns=get_column_from_table(customer_id, table_name)
            for column_name in table_columns:
                column_detail=columns[column_name]
                
                if column_detail['is_priority']==1 and column_detail['type'] in ['DATE', 'TIME']:
                   table['ai_context']['default_datetime_field']=column_name 
                
                #add ai_context
                column_ai_text={'ai_name': column_detail['comment'], 'property': 'normal'}
                
                if column_detail['format']:
                    column_ai_text['ai_type']=column_detail['format']
                    if column_detail['format']=="money":
                        column_ai_text['property']="measure"
                        
                if column_detail['is_detail']==1:
                    column_ai_text['property']="detail_only"
                if column_detail['is_percent']==1:
                    column_ai_text['ai_type']='ratio'
                
                #add lookup
                lookup_values=get_column_lookup_option(customer_id, column_name)
                if lookup_values:
                    column_ai_text['ai_type']='enum'
                    column_ai_text['value_list']=lookup_values
                    column_ai_text['property']="dimension"
                
                #add num_format
                num_format={}
                for c in ["unit", "num_level", "num_decimal"]:
                    if c in column_detail and column_detail[c]:
                        num_format[c]=column_detail[c]
                
                column_note=column_detail.get('note')
                if column_note is not None and str(column_note).strip()!='':
                    column_ai_text['note']=column_note

                column={'name': column_name, 'type': column_detail['type']}
                column_description=column_detail.get('description')
                if column_description is not None and str(column_description).strip()!='':
                    column['description']=column_description
                column['ai_context']=column_ai_text
                    
                if num_format:
                    column['num_format']=num_format
            
                table['fields'].append(column)
            
            yaml_data['tables'][table_name]=table
        
        #add joins
        yaml_data['relationships']={}
        joins=get_table_joins(customer_id)
        
        for table_name, join_class in joins.items():
            if table_name in subject_tables:
                join_list=join_class.getJoinList()
                
                #print(join_list)
                
                for join in join_list:
                    op=join[0]
                    table2_name=join[1].strip()
                    exp=join[2].strip().lower()
                    weight=join[3]
                    
                    #print(exp)
                    
                    join_name=f"{table_name} to {table2_name}"
                    
                    if join_name not in yaml_data['relationships'] and table2_name+" to "+table_name not in yaml_data['relationships']:
                    
                        from_columns=[]
                        to_columns=[]
                        
                        cond_list=exp.split(" and ")
                        for cond in cond_list:
                            cols=cond.split("=")
                            for col in cols:
                                col_name=col.strip().lower()
                                if col_name.startswith(table_name.lower()+"."):
                                   col_name=col.strip()[len(table_name)+1:].strip() #remove table_name
                                   from_columns.append(col_name)
                                elif col_name.startswith(table2_name.lower()+"."):
                                   col_name=col.strip()[len(table2_name)+1:].strip() #remove table_name
                                   to_columns.append(col_name)
                                   
                        if op.endswith("11") or op.endswith("1N") or op.endswith("N1"):
                            op=op[:-2]
                        
                        join_yaml={'from':table_name, 'to':table2_name, "from_columns":from_columns, "to_columns":to_columns, "join_operator":op.lower()}
                        #print(join_yaml)
                        #exit(0)
                        
                        yaml_data['relationships'][join_name]=join_yaml
        
        #print(yaml_data['relationships'])
        #exit(0)
        
        #add synonyms
        yaml_data['terms']=[]
        synonyms=get_customer_synonyms(customer_id)
        #synonyms[word]={"id":id, "synonym":synonym, 'id_type':'synonym'}
        for word, synonym in synonyms.items():
            if "." in word: #subject or table phrase
                parts=word.split(".")
                if parts[0].isdigit():
                    s_id=int(parts[0])
                    if s_id == subject_id:
                        word=parts[1]
                        yaml_data['terms'].append({"term":word, "synonym":synonym['synonym']})
            else:
                yaml_data['terms'].append({"term":word, "synonym":synonym['synonym']})
                
        #add knowledges
        table_phrases=get_table_phrases(customer_id)
        #phrase_detail={'id':phrase_id, 'type':'phrase','status':status, 'desc':desc, 'id_type':"phrase"}
        subject_table_ai_names=[getCommentForObject(customer_id, table_name) for table_name in subject_tables]
        #print(subject_table_ai_names)
        #exit(0)
        
        for phrase, phrase_detail in table_phrases.items():
            if phrase_detail['type']=='phrase':
                this_subject=True
                if "." in phrase: #subject or table phrase
                    parts=phrase.split(".")
                    if parts[0].isdigit():
                        s_id=int(parts[0])
                        if s_id != subject_id: 
                            this_subject=False
                        else:
                            phrase=parts[1]
                    else:
                        #table_name=mapCommentToObject(customer_id, parts[0])
                        if table_name is None or table_name not in subject_table_ai_names:
                             this_subject=False
               
                if this_subject:
                    phrase_desc=phrase_detail['desc']
                    yaml_data['terms'].append({"term":phrase, "description":phrase_desc})
                
        #add rule/prompt
        yaml_data['rules']=[]
        rules=get_customer_prompts(customer_id)
                
        for p in rules:
            if p["subject_id"] is None or p["subject_id"]==subject_id:
                rule={}
                if "name" in p:
                    rule["name"]=p["name"]
                if "description" in p:
                    rule["description"]=p["description"]
                if "definition" in p:
                    rule["definition"]=p["definition"]
                
                yaml_data['rules'].append(rule)
        
        #yaml_data['metrics']={}
        
    return yaml_data

def get_column_lookup_option(customer_id, column):

    #print("In get_column_lookup_value:  "+column)
    column_ai_name=getCommentForObject(customer_id, column)
    #print("column="+column_ai_name)
    
    if column_ai_name == None:
        return None
    
    #get valid values for the column
    column_value_option=[]
    table_phrases=get_table_phrases(customer_id)
    
    #print(table_phrases)
    
    for phrase, detail in table_phrases.items():
        if detail['type']=='lookup':
            if phrase.startswith(column_ai_name):
                #Need keep upper or lower case
                #value= phrase.split(".")[-1].lower()
                value= phrase.split(".")[-1]
                column_value_option.append(value)
    
    #print(column_value_option)
    #exit(0)
    return column_value_option
