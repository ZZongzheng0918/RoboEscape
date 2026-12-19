import ws18 as w
base={'store':False,'model':'gpt-6.2-sol','max_output_tokens':4096,'stream':True,'service_tier':'default','tools':[{'type':'function'}],'reasoning':{'effort':'medium'}}
prompt=[{'role':'developer','content':'d'},{'role':'user','content':'u'}]
turns=[]
state=None
cached=None
nincr=0
for i in range(320):
    req={**base,'input':prompt+sum(turns,[])}
    if i%73==0:state=None
    encoded=w.encode(req,state)
    assert 'stream' not in encoded
    assert all(encoded[k]==v for k,v in base.items() if k!='stream')
    if 'previous_response_id' in encoded:
        assert encoded['previous_response_id']=='id'+str(i-1)
        rehydrated=cached+encoded['input']
        nincr+=1
    else:rehydrated=encoded['input']
    assert rehydrated==req['input']
    output=[{'type':'function_call','arguments':'{}','call_id':str(i),'name':'observe'}]
    result={'id':'id'+str(i),'output':output}
    cached=rehydrated+output
    state=w.save(req,result)
    turns.append(output+[{'type':'function_call_output','call_id':str(i),'output':[{'type':'input_image','image_url':'fixture'+str(i)}]}])
    if i>0 and i%37==0:turns=turns[-12:]
    changed={**req,'input':[{'role':'user','content':'other'}]+cached[1:]+[{}]}
    assert 'previous_response_id' not in w.encode(changed,state)
assert nincr==307
print('320 turns preserved. 307 incremental, 13 full. Changed prefixes force a full input.')
