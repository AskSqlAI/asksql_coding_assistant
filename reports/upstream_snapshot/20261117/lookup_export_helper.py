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
