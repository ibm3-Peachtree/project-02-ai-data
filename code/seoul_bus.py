import pandas as pd
from neo4j import GraphDatabase

class SeoulBus:
    def __init__(self, neo4j_app):
        # 1. dtype 옵션을 추가하여 앞의 '0'이 잘리는 것을 원천 차단합니다.
        self.busstops_csv = pd.read_excel(
            '../data/서울시버스정류소위치정보(20260226).xlsx',
            dtype={'ARS_ID': str, 'NODE_ID': str}
        )
        
        # 결측치를 처리하고, 서울 ARS_ID 표준 자리수인 5자리로 맞추며 앞을 0으로 채웁니다.
        self.busstops_csv['ARS_ID'] = self.busstops_csv['ARS_ID'].fillna('').astype(str).str.strip()
        self.busstops_csv['ARS_ID'] = self.busstops_csv['ARS_ID'].apply(lambda x: x.split('.')[0].zfill(5) if x else '없음')
        
        self.busstops_csv = self.busstops_csv.drop_duplicates(subset=['ARS_ID'])
        
        # 2. 노선 정보 및 정류소 정보 로드
        bus_nums_df = pd.read_excel('../data/서울시버스노선기본정보(20260506).xlsx')
        
        self.bus_route_csv = pd.read_excel(
            '../data/서울시버스노선별정류소정보(20260506).xlsx',
            dtype={'NODE_ID': str, 'ROUTE_ID': str}
        )
        self.bus_route_csv['순번'] = pd.to_numeric(self.bus_route_csv['순번']).astype(int)

        # 3. 효율적인 ROUTE_ID 가져오기 (매핑 테이블 생성)
        route_id_map = self.bus_route_csv[['노선명', 'ROUTE_ID']].drop_duplicates(subset=['노선명'])
        
        # 4. 데이터 병합: 노선기본정보에 ROUTE_ID 붙이기
        self.bus_nums_csv = pd.merge(
            bus_nums_df, 
            route_id_map, 
            left_on='노선번호', 
            right_on='노선명', 
            how='left'
        ).drop_duplicates(subset=['노선번호'])

        self.bus_nums_csv['유형'] = self.bus_nums_csv['유형'].fillna('심야')
        self.bus_nums_csv['배차간격'] = pd.to_numeric(self.bus_nums_csv['배차간격']).fillna(0).astype(int)
        
        # 운행시간 데이터셋 로드 (정류장 간 시간대별 소요시간 데이터)
        self.bus_time_df = pd.read_csv(
            '../data/tpss_route_section_speedh_2026.05.04-05.10.csv', 
            dtype={'노선_ID': str, '출발_정류장_ID': str, '도착_정류장_ID': str}, encoding='cp949'
        )
        
        self.app = neo4j_app
        
    def add_seoul_busstops(self, tx, node_id, ars_id, name, x, y, stop_type):
        # 마스터 정류소 노드는 기존과 동일하게 :Station 라벨과 물리적 좌표를 갖습니다.
        query = """
        MERGE (s:Station {node_id: $node_id})
        ON CREATE SET s.name = $name, 
                      s.x = $x, 
                      s.y = $y, 
                      s.ars_id = $ars_id, 
                      s.stop_type = $stop_type,
                      s.type = 'BUS',
                      s.is_master = true
        ON MATCH SET  s.name = $name, 
                      s.x = $x, 
                      s.y = $y, 
                      s.ars_id = $ars_id, 
                      s.stop_type = $stop_type,
                      s.type = 'BUS',
                      s.is_master = true
        """
        tx.run(query, node_id=node_id, ars_id=ars_id, name=name, x=x, y=y, stop_type=stop_type)
    
    def generate_seoul_busstops(self):
        with self.app.driver.session() as session:
            print("마스터 버스 정류소(:Station) 입력 시작...")
            for _, row in self.busstops_csv.iterrows():
                session.execute_write(
                    self.add_seoul_busstops, 
                    str(row['NODE_ID']),
                    str(row['ARS_ID']),
                    row['정류소명'], 
                    float(row['X좌표']), 
                    float(row['Y좌표']),
                    row['정류소타입'] 
                )
            print(f"총 {len(self.busstops_csv)}개의 마스터 버스 정류소 완료!")
        
    def add_seoul_buses(self, tx, route_id, num, bus_type, startpoint, endpoint, starttime, endtime, term):
        query = """
        MERGE (r:Route {route_id: $route_id})
        ON CREATE SET r.num = $num,
                      r.bus_type = $bus_type, 
                      r.startpoint = $startpoint, 
                      r.endpoint = $endpoint, 
                      r.starttime = $starttime, 
                      r.endtime = $endtime, 
                      r.term = $term,
                      r.type = 'BUS',
                      r.region = '서울'
        ON MATCH SET  r.num = $num,
                      r.bus_type = $bus_type, 
                      r.startpoint = $startpoint, 
                      r.endpoint = $endpoint, 
                      r.starttime = $starttime, 
                      r.endtime = $endtime, 
                      r.term = $term,
                      r.type = 'BUS',
                      r.region = '서울'
        """
        tx.run(query, route_id=route_id, num=num, bus_type=bus_type, 
               startpoint=startpoint, endpoint=endpoint, 
               starttime=starttime, endtime=endtime, term=term)
        
    def generate_seoul_buses(self):
        with self.app.driver.session() as session:
            print("버스 노선(:Route) 입력 시작...")
            self.bus_nums_csv['ROUTE_ID'] = self.bus_nums_csv['ROUTE_ID'].fillna('')

            for _, row in self.bus_nums_csv.iterrows():
                if row['ROUTE_ID'] == '' or row['ROUTE_ID'] == '0':
                    continue
                    
                session.execute_write(
                    self.add_seoul_buses, 
                    str(row['ROUTE_ID']),    
                    str(row['노선번호']),
                    str(row['유형']), 
                    str(row['기점명']), 
                    str(row['종점명']), 
                    str(row['첫차시간']),
                    str(row['막차시간']),
                    int(row['배차간격'])
                )
            print(f"총 {len(self.bus_nums_csv)}개의 버스 노선 처리 완료!")
            
    def generate_seoul_bus_rels(self):
        with self.app.driver.session() as session:
            print("1단계: 서울 노선별 플랫폼 정류소 노드 생성 및 마스터 노드 연결(BOARD/ALIGHT) 중...")
            stop_data = self.bus_route_csv.to_dict('records')
            
            # ⭐️ [핵심 수정] 노선별 플랫폼 노드("120000094_6511")를 생성하고
            # 마스터 노드와의 사이에 탑승(BOARD, 대기시간 5.7분 반영) 및 하차(ALIGHT, 0분) 관계를 맺습니다.
            platform_and_stops_query = """
            UNWIND $batch AS row
            MATCH (r:Route {route_id: row.ROUTE_ID})
            MATCH (m:Station {node_id: row.NODE_ID})
            
            // 노선별 전용 플랫폼 노드 식별자 설정 (예: "120000094_6511")
            WITH r, m, row, m.node_id + "_" + row.노선명 AS platform_id
            
            // 플랫폼 노드 생성
            MERGE (p:Station {node_id: platform_id})
            ON CREATE SET p.name = m.name + " (" + row.노선명 + ")",
                          p.x = m.x,
                          p.y = m.y,
                          p.ars_id = m.ars_id,
                          p.type = 'BUS',
                          p.route_id = r.route_id,
                          p.route_num = r.num,
                          p.is_master = false
                          
            // 노선 소속 관계 연결
            MERGE (r)-[rel:STOPS_AT]->(p)
            SET rel.sequence = row.순번
            
            // 마스터 정류소와 플랫폼 간의 링크 연결 (환승 비용 제어의 핵심)
            // 탑승(BOARD) 시 분석 데이터인 버스 대기 시간 5.7분을 초단위(342초)로 주입
            MERGE (m)-[b:BOARD]->(p)
            ON CREATE SET b.duration_normal = 342, b.duration_rush = 342, b.type = 'BUS'
            
            // 하차(ALIGHT) 비용은 0초
            MERGE (p)-[a:ALIGHT]->(m)
            ON CREATE SET a.duration_normal = 0, a.duration_rush = 0, a.type = 'BUS'
            """
            session.run(platform_and_stops_query, batch=stop_data)
            
            print("2단계: Pandas 벡터화 연산으로 시간대별 운행시간 가공 중...")
            rush_cols = ['운행시간_07시', '운행시간_08시', '운행시간_09시', '운행시간_17시', '운행시간_18시', '운행시간_19시']
            normal_cols = [f'운행시간_{str(i).zfill(2)}시' for i in range(24) if f'운행시간_{str(i).zfill(2)}시' not in rush_cols]
            
            df_temp = self.bus_time_df.copy()
            for col in rush_cols + normal_cols:
                df_temp[col] = df_temp[col].where(df_temp[col] > 0)
            
            df_temp['duration_rush'] = df_temp[rush_cols].mean(axis=1).fillna(180).astype(int)
            df_temp['duration_normal'] = df_temp[normal_cols].mean(axis=1).fillna(120).astype(int)
            
            time_processed_list = df_temp[['노선_ID', '출발_정류장_ID', '도착_정류장_ID', 'duration_rush', 'duration_normal']].rename(
                columns={'노선_ID': 'route_id', '출발_정류장_ID': 'start_id', '도착_정류장_ID': 'end_id'}
            ).to_dict('records')
            
            print("3단계: 서울 플랫폼 정류소 간 경로(NEXT_STOP) 격리 연결 중...")
            # ⭐️ [핵심 수정] NEXT_STOP 관계가 마스터 노드가 아닌 노선별 플랫폼 노드("ID_노선명") 간에 생성되도록 매핑합니다.
            next_stop_query = """
            UNWIND $time_batch AS batch
            MATCH (r:Route {route_id: batch.route_id})
            
            // 출발지와 도착지의 플랫폼 노드를 노선명을 결합하여 직접 정밀 타겟팅
            MATCH (p1:Station {node_id: batch.start_id + "_" + r.num})
            MATCH (p2:Station {node_id: batch.end_id + "_" + r.num})
            
            MATCH (r)-[rel1:STOPS_AT]->(p1)
            MATCH (r)-[rel2:STOPS_AT]->(p2)
            WHERE rel2.sequence = rel1.sequence + 1
            
            WITH p1, p2, r, batch,
                 point({longitude: toFloat(p1.x), latitude: toFloat(p1.y)}) AS p1_geo,
                 point({longitude: toFloat(p2.x), latitude: toFloat(p2.y)}) AS p2_geo
                 
            // 이제 NEXT_STOP은 오직 6511 플랫폼끼리만, 5524 플랫폼끼리만 개별적으로 흐르게 됩니다.
            MERGE (p1)-[n:NEXT_STOP {route_id: r.route_id}]->(p2)
            ON CREATE SET n.route_num = r.num,
                          n.distance = toInteger(round(point.distance(p1_geo, p2_geo))),
                          n.duration_rush = toInteger(batch.duration_rush),
                          n.duration_normal = toInteger(batch.duration_normal),
                          n.type = 'BUS'
            ON MATCH SET  n.route_num = r.num,
                          n.distance = toInteger(round(point.distance(p1_geo, p2_geo))),
                          n.duration_rush = toInteger(batch.duration_rush),
                          n.duration_normal = toInteger(batch.duration_normal),
                          n.type = 'BUS'
            """
            session.run(next_stop_query, time_batch=time_processed_list)
            print("서울 멀티레이어 버스 플랫폼(NEXT_STOP) 데이터 연결 대성공!")